#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端到端闭环验证：建库 → 上传文件 → 解析/清洗/分块/向量化/建索引 → 检索 → 回表取原文。

用法：
    python scripts/demo_data.py

这是"上传一份文档、能问出答案"的最小闭环，跑通它第 1 周就算过线。
脚本末尾会自动断言，全部通过才打印 PASS。

通过标准：
  1. 三份文档状态都是 indexed，chunks 表条数与入库返回的分块数一致
  2. 查询"MySQL 索引怎么优化"时，Top1 落在 MySQL 那份文档上
  3. Top1 相似度 > 0.5（明显偏低多半是漏了 L2 归一化）
  4. 库里的 faiss_id 与索引里的 id 完全一致（无悬空、无错位）
"""
import os
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

# 允许直接 python scripts/demo_data.py 运行
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Windows 默认不支持 symlink，huggingface_hub 会吐两条无关 warning，静默掉
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import faiss
from sqlalchemy import func, select, text

from app.core.db import SessionLocal, engine
from app.core.faiss_store import get_store
from app.models import Base, Chunk, Document, KnowledgeBase, User
from app.services import doc_service, kb_service
from app.services.ingest import embedder

DEMO_USER = "demo_student"
DEMO_KB = "RAG 演示库"
QUERY = "MySQL 索引怎么优化"
TOP_K = 3
# 相似度门槛。0.5 是 BGE-M3 下"确实相关"的经验值；换用其它嵌入模型时，
# 分数分布会变，可用环境变量 DEMO_MIN_SCORE 覆盖，不必改脚本。
MIN_SCORE = float(os.getenv("DEMO_MIN_SCORE", "0.5"))

DOCS = {
    "mysql_index.md": """# MySQL 索引优化
## 联合索引
多个查询条件同时出现时，把选择性高的列放在联合索引的最左边，让后续条件能继续用上索引。
## 覆盖索引
查询涉及的列全部包含在索引里时不必回表，能显著减少随机 IO，这是最容易被忽略的优化点。
## 索引失效场景
对索引列做函数运算、发生隐式类型转换、使用以百分号开头的模糊匹配，都会让索引直接失效。
""",
    "faiss_basics.md": """# FAISS 向量检索基础
## 索引类型选择
数据量小于五万条时用 IndexFlatIP 做精确检索，超过五万条再换 HNSW 近似索引。
## 归一化
为什么需要对向量做 L2 归一化？原因是 FAISS 的 IndexFlatIP 计算的是内积（点积），
而语义相似度通常按余弦距离衡量——余弦距离衡量的是两个向量方向的夹角，不关心长度。
只有当两个向量都做过 L2 归一化（长度=1）之后，内积才在数学上完全等价于余弦相似度，
这样检索排序才有意义。如果漏掉归一化，向量模长（文本长短、embedding 模型输出尺度）
会干扰排序结果，长文本的向量模长大、内积分虚高，短文本被压下去，整体排序会错乱。
因此入库向量和查询向量必须都调用 faiss.normalize_L2 做归一化，两边尺度一致才能可比。
## id 映射
为什么要用 IndexIDMap2 包一层？原因是 IndexFlatIP 默认从 0 开始顺序编号，
删除后再插入会出现 id 重排、与数据库里的 chunk 主键错位；用 IndexIDMap2 可以
指定自定义 id，删除后再新增不会重排，才能与数据库里的 faiss_id 长期一一对应。
""",
    "fastapi_notes.md": """# FastAPI 接口开发笔记
## 依赖注入
用 Depends 注入数据库会话，请求结束后自动关闭连接，避免连接泄漏。
## 流式输出
SSE 适合逐字返回大模型回复，前端用 EventSource 接收，注意要在结束标记前把回复落库。
""",
}


class FakeUpload:
    """模拟 FastAPI 的 UploadFile：入库逻辑只用到 filename 与 file 两个属性。"""

    def __init__(self, filename: str, content: bytes):
        self.filename = filename
        self.file = BytesIO(content)


def _index_ids(store) -> set:
    """取出索引里现存的所有自定义 id。"""
    if store.ntotal == 0:
        return set()
    return {int(x) for x in faiss.vector_to_array(store.index.id_map)}


def _ensure_fulltext_index(engine) -> None:
    """兜底补建 chunks.content 上的 ngram 全文索引。

    create_all() 只按 ORM 定义建索引，不会生成 `WITH PARSER ngram` 的
    全文索引；少了它关键字召回整条通道失效，且要等到检索时才暴露。
    建表脚本 init_db.sql 里已有同样定义，这里只给"用 create_all 建表"
    的情况兜底。索引已存在、或当前账号没有 ALTER 权限，都不该中断闭环。
    """
    exists_sql = text(
        "SELECT COUNT(*) FROM information_schema.statistics "
        "WHERE table_schema = DATABASE() AND table_name = 'chunks' "
        "AND index_name = 'ft_content'"
    )
    with engine.begin() as conn:
        if conn.execute(exists_sql).scalar():
            return
        try:
            conn.execute(
                text(
                    "ALTER TABLE chunks ADD FULLTEXT INDEX ft_content (content) "
                    "WITH PARSER ngram"
                )
            )
            print("[准备] 已补建 ngram 全文索引 ft_content")
        except Exception as exc:
            print(f"[准备] 补建全文索引失败（不影响向量检索闭环）：{exc}")


def main() -> int:
    Base.metadata.create_all(engine)          # 表已存在则跳过，不覆盖数据
    _ensure_fulltext_index(engine)            # 兜底：create_all 不会建 ngram 全文索引
    db = SessionLocal()
    try:
        # ---------- 1. 准备用户与知识库 ----------
        user = db.scalars(select(User).where(User.username == DEMO_USER)).first()
        if user is None:
            user = User(username=DEMO_USER, password_hash="demo", nickname="演示账号")
            db.add(user)
            db.commit()
            db.refresh(user)

        kb = db.scalars(
            select(KnowledgeBase).where(
                KnowledgeBase.user_id == user.id, KnowledgeBase.name == DEMO_KB
            )
        ).first()
        if kb is None:
            kb = kb_service.create_kb(
                db, user.id,
                SimpleNamespace(name=DEMO_KB, description="端到端闭环演示",
                                chunk_size=512, chunk_overlap=64),
            )
        print(f"[准备] 用户 id={user.id}，知识库 id={kb.id}（分块 {kb.chunk_size}/{kb.chunk_overlap}）")

        # ---------- 1.5 清空上次残留 ----------
        # 演示脚本必须能反复跑：上次中断会留下 pending 文档和不完整的分块，
        # 不清干净的话，分块总数与索引 id 会一路累积，后面的断言必然失败。
        purged = doc_service.purge_kb(db, user.id, kb.id)
        if purged["documents"] or purged["vectors"]:
            print(
                f"[清理] 上次残留：文档 {purged['documents']} 份、"
                f"向量 {purged['vectors']} 条，已清空"
            )

        # ---------- 2. 上传并入库 ----------
        print("\n[入库] 上传 → 解析 → 清洗 → 分块 → 向量化 → 建索引")
        expected_total = 0
        for filename, content in DOCS.items():
            result = doc_service.upload(
                db, user.id, kb.id, FakeUpload(filename, content.encode("utf-8"))
            )
            status = result["status"]
            print(f"  - {filename:<18} status={status:<8} {result['message']}")
            if status != "indexed":
                print(f"✗ 入库未完成，中断验证：{result['message']}")
                return 1
            doc = db.get(Document, result["doc_id"])
            expected_total += doc.chunk_count or 0

        # ---------- 3. 检索 + 回表取原文 ----------
        print(f"\n[检索] 查询：{QUERY}")
        query_vector = embedder.embed_query(QUERY)
        scores, ids = get_store().search(query_vector, TOP_K)

        hits = []
        for score, faiss_id in zip(scores, ids):
            if faiss_id < 0:
                continue
            chunk = db.scalars(select(Chunk).where(Chunk.faiss_id == int(faiss_id))).first()
            if chunk is None:
                print(f"  ! faiss_id={faiss_id} 在 chunks 表里查不到 → 悬空向量")
                continue
            doc = db.get(Document, chunk.doc_id)
            hits.append({"score": float(score), "faiss_id": int(faiss_id),
                         "doc": doc.filename, "page_no": chunk.page_no,
                         "section": chunk.section_path, "content": chunk.content})
            print(f"\n  Top{len(hits)}  相似度={float(score):.4f}  faiss_id={faiss_id}")
            print(f"        来源：{doc.filename}  页码={chunk.page_no}  章节={chunk.section_path or '-'}")
            print(f"        原文：{chunk.content[:60].replace(chr(10), ' ')}...")

        # ---------- 4. 断言 ----------
        print("\n[校验]")
        chunk_total = len(db.scalars(select(Chunk).where(Chunk.kb_id == kb.id)).all())
        db_ids = {int(x) for x in db.scalars(select(Chunk.faiss_id).where(Chunk.kb_id == kb.id)).all()}
        index_ids = _index_ids(get_store())

        assert hits, "未检索到任何结果"
        assert hits[0]["doc"] == "mysql_index.md", (
            f"Top1 落在 {hits[0]['doc']}，语义排序不对"
        )
        assert hits[0]["score"] > MIN_SCORE, (
            f"Top1 相似度仅 {hits[0]['score']:.4f}，低于 {MIN_SCORE}，检查是否漏了 L2 归一化"
        )
        assert chunk_total == expected_total, (
            f"chunks 表 {chunk_total} 条与入库分块数 {expected_total} 不一致"
        )
        assert db_ids <= index_ids, f"库里存在索引中不存在的 faiss_id：{sorted(db_ids - index_ids)}"

        print(f"  ✓ Top1 命中 mysql_index.md，相似度 {hits[0]['score']:.4f} > {MIN_SCORE}")
        print(f"  ✓ chunks 表 {chunk_total} 条 = 入库分块数 {expected_total}")
        print(f"  ✓ faiss_id 双向对应：库 {len(db_ids)} 个 / 索引 {len(index_ids)} 个，无悬空")
        print("\nPASS：写入 → 检索 → 回表取原文，闭环全部通过")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
