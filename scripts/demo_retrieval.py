#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检索链路验证：双路召回 → RRF 融合 → 重排 → 拒答 → 越权过滤。

前置：无需手工准备数据。脚本先检查演示数据是否就绪，缺失时自动调用
scripts/demo_data.py 的入库流程补齐；随后另建一个「干扰库」并入库一份与
主库主题高度相似的文档，专门用来验证 kb_id 过滤确实生效。

用法：
    python scripts/demo_retrieval.py

通过标准（4 条）：
  1. "MySQL 索引怎么优化" 的 Top1 落在主库 mysql_index.md，向量相似度高于阈值
  2. 结果里至少有一条由向量与关键词两路共同命中（说明混合检索有效）
  3. 与知识库无关的问题触发拒答，返回空列表
  4. 主库结果中不含干扰库的任何分块，干扰库也只返回自己的分块

说明：RETRIEVAL_TOP_K / SCORE_THRESHOLD / RRF_K / FAISS_TOP_K 取自 .env；
知识库自身的 top_k / score_threshold 覆盖全局默认值。
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import select

import demo_data
from app.core.db import SessionLocal
from app.models import Chunk, KnowledgeBase, User
from app.services import doc_service, kb_service
from app.services.retrieval.retriever import retrieve

OTHER_KB = "干扰库（越权过滤验证）"
TOP_K = 3
MIN_SCORE = float(os.getenv("DEMO_MIN_SCORE", "0.5"))

# 与主库 mysql_index.md 讲同一件事、只换了措辞：向量和关键词两路都会盯上它。
# 只要 kb_id 过滤漏了一处，它就会顶掉主库的 Top1，一眼能看出来。
DISTRACTOR = """# MySQL 索引优化要点（另一份）
## 联合索引的列顺序
多个条件同时出现时，选择性最高的列要放在联合索引的最左边，后面的条件才能继续走索引。
## 覆盖索引省回表
查询涉及的列全都包含在索引里时不需要回表，随机 IO 会明显减少，这一点最容易被忽略。
## 让索引失效的写法
对索引列做函数运算、发生隐式类型转换、用百分号开头的模糊匹配，索引都会直接失效。
"""


def _ensure_demo_data() -> None:
    """演示数据缺失时补跑一次入库流程（demo_data.main 自身幂等）。"""
    db = SessionLocal()
    try:
        user = db.scalars(
            select(User).where(User.username == demo_data.DEMO_USER)
        ).first()
        kb = None
        if user is not None:
            kb = db.scalars(
                select(KnowledgeBase).where(
                    KnowledgeBase.user_id == user.id,
                    KnowledgeBase.name == demo_data.DEMO_KB,
                )
            ).first()
        ready = (
            kb is not None
            and db.scalars(select(Chunk.id).where(Chunk.kb_id == kb.id).limit(1)).first()
            is not None
        )
    finally:
        db.close()

    if ready:
        return
    print("[准备] 演示数据缺失，先执行 scripts/demo_data.py 的入库流程\n")
    if demo_data.main() != 0:
        raise SystemExit("演示数据准备失败：请先单独跑通 scripts/demo_data.py")


def _ensure_other_kb(db, user_id: int) -> KnowledgeBase:
    """建干扰库并入库一份相似文档。

    必须真的写入向量：一个空库当然什么也召不回，"过滤生效"就成了假象。
    """
    kb = db.scalars(
        select(KnowledgeBase).where(
            KnowledgeBase.user_id == user_id, KnowledgeBase.name == OTHER_KB
        )
    ).first()
    if kb is None:
        kb = kb_service.create_kb(
            db,
            user_id,
            SimpleNamespace(
                name=OTHER_KB,
                description="越权过滤验证专用，与主库内容高度相似",
                chunk_size=512,
                chunk_overlap=64,
            ),
        )
        db.commit()
        db.refresh(kb)

    has_chunk = (
        db.scalars(select(Chunk.id).where(Chunk.kb_id == kb.id).limit(1)).first()
        is not None
    )
    if not has_chunk:
        result = doc_service.upload(
            db,
            user_id,
            kb.id,
            demo_data.FakeUpload("mysql_other.md", DISTRACTOR.encode("utf-8")),
        )
        print(f"[准备] 干扰库入库 mysql_other.md → status={result['status']}")
        if result["status"] != "indexed":
            raise SystemExit(f"干扰库入库失败：{result['message']}")
        db.commit()
    return kb


def _show(query: str, hits) -> None:
    """打印一次检索的明细。"""
    print(f"\n[检索] 「{query}」")
    if not hits:
        print("  → 拒答：知识库里没有相关内容")
        return
    for i, h in enumerate(hits, start=1):
        print(
            f"  Top{i}  score={h['score']:.4f}  rrf={h['rrf_score']:.5f}  "
            f"命中路线={'+'.join(h['matched_by'])}"
        )
        print(
            f"        来源：{h['filename']}  第{h['page_no']}页  "
            f"章节={h['section_path'] or '-'}  faiss_id={h['faiss_id']}"
        )
        print(f"        原文：{h['content'][:56].replace(chr(10), ' ')}...")


def main() -> int:
    _ensure_demo_data()

    db = SessionLocal()
    try:
        user = db.scalars(
            select(User).where(User.username == demo_data.DEMO_USER)
        ).first()
        if user is None:
            raise SystemExit("演示用户不存在，请先跑通 scripts/demo_data.py")
        kb = db.scalars(
            select(KnowledgeBase).where(
                KnowledgeBase.user_id == user.id,
                KnowledgeBase.name == demo_data.DEMO_KB,
            )
        ).first()
        other = _ensure_other_kb(db, user.id)

        main_ids = {
            int(x)
            for x in db.scalars(
                select(Chunk.faiss_id).where(Chunk.kb_id == kb.id)
            ).all()
        }
        other_ids = {
            int(x)
            for x in db.scalars(
                select(Chunk.faiss_id).where(Chunk.kb_id == other.id)
            ).all()
        }
        print(
            f"\n[准备] 主库 id={kb.id} 共 {len(main_ids)} 条向量；"
            f"干扰库 id={other.id} 共 {len(other_ids)} 条向量"
        )

        # ---------- 用例 1：主库正常检索 ----------
        hits = retrieve(kb.id, demo_data.QUERY, top_k=TOP_K)
        _show(demo_data.QUERY, hits)

        # ---------- 用例 2：无关问题 → 应拒答 ----------
        refuse_q = "今天天气怎么样，适合出门吗"
        refuse_hits = retrieve(kb.id, refuse_q, top_k=TOP_K)
        _show(refuse_q, refuse_hits)

        # ---------- 用例 3：干扰库自查，验证隔离是双向的 ----------
        other_hits = retrieve(other.id, demo_data.QUERY, top_k=TOP_K)
        _show(f"[干扰库 id={other.id}] {demo_data.QUERY}", other_hits)

        # ---------- 断言 ----------
        print("\n[校验]")
        assert hits, "主库检索未返回任何结果"
        assert hits[0]["filename"] == "mysql_index.md", (
            f"Top1 落在 {hits[0]['filename']}，语义排序不对"
        )
        vscore = hits[0].get("vector_score")
        assert vscore is not None and vscore > MIN_SCORE, (
            f"Top1 向量相似度 {vscore}，未超过 {MIN_SCORE}，检查归一化与阈值配置"
        )
        print(f"  ✓ Top1 = mysql_index.md，向量相似度 {vscore:.4f} > {MIN_SCORE}")

        both = [h for h in hits if len(h["matched_by"]) >= 2]
        assert both, (
            "没有一条结果被向量与关键词两路同时命中："
            "要么 ngram 全文索引没建，要么融合没接上"
        )
        print(f"  ✓ 双路共同命中 {len(both)} 条，RRF 融合生效")

        assert not refuse_hits, f"无关问题竟召回 {len(refuse_hits)} 条，拒答失效"
        print("  ✓ 无关问题正确拒答（返回空列表）")

        leaked = [h for h in hits if h["faiss_id"] in other_ids]
        assert not leaked, (
            f"主库结果里混入干扰库分块：{[(h['filename'], h['faiss_id']) for h in leaked]}"
        )
        assert all(h["faiss_id"] in main_ids for h in hits), (
            "主库结果里出现不属于该库的 faiss_id"
        )
        print("  ✓ 无跨库泄漏：主库结果全部属于本库")

        assert other_hits, "干扰库自己检索不到内容，隔离验证没有意义"
        assert all(h["faiss_id"] in other_ids for h in other_hits), (
            "干扰库结果里混入了其它库的分块"
        )
        print("  ✓ 干扰库只返回自己的分块")

        print("\nPASS：双路召回 → RRF 融合 → 重排 → 拒答 → 越权过滤，全部通过")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
