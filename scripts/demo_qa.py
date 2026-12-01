#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成层闭环验证：检索 → Prompt 拼装 → LLM 生成 → 引用抽取 → 拒答识别。

默认跑 Mock LLM（不联网、不消耗 key）；加 --real 且在 .env 配置 OPENAI_API_KEY
后切到真实模型。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.config import settings                 # noqa: E402
from app.core.db import init_db, SessionLocal       # noqa: E402
from app.services import kb_service, qa_service      # noqa: E402
from app.models.document import Document              # noqa: E402
from app.models.knowledge_base import KnowledgeBase   # noqa: E402


KB_NAME = "RAG 演示库"
USER_ID = 1


def _ensure_kb() -> KnowledgeBase:
    with SessionLocal() as s:
        kb = kb_service.get_by_name(s, USER_ID, KB_NAME)
        if kb is None:
            raise SystemExit(f"[错误] 知识库『{KB_NAME}』不存在，请先运行 scripts/demo_data.py")
        s.expunge(kb)  # 脱离会话，保证后续访问属性不触发 expired 加载
    return kb


def _has_indexed_docs(kb_id: int) -> bool:
    with SessionLocal() as s:
        n = s.query(Document).filter(
            Document.kb_id == kb_id, Document.status == "indexed"
        ).count()
    return n > 0


def main(use_real: bool = False) -> int:
    if use_real:
        import os
        os.environ["LLM_PROVIDER"] = "openai_compat"
        # 重新加载 settings（清 lru_cache）
        from app.core import config
        config.get_settings.cache_clear()
        global settings
        from app.core.config import get_settings
        settings = get_settings()
        # 重新触发环境变量注入
        from app.core import config as cfg_mod
        cfg_mod.settings = settings
        mode_str = "真实 LLM（OpenAI 兼容）"
        if not settings.OPENAI_API_KEY:
            print("[警告] 未配置 OPENAI_API_KEY，回退到 Mock")
            use_real = False
            mode_str = "Mock LLM（回退）"
    else:
        mode_str = "Mock LLM（不联网，加 --real 且在 .env 填 OPENAI_API_KEY 可切真实模型）"

    init_db()

    kb = _ensure_kb()
    print(f"[准备] 演示库 id={kb.id}")
    if not _has_indexed_docs(kb.id):
        raise SystemExit("[错误] 该知识库没有已入库的文档，请先运行 scripts/demo_data.py")
    print(f"[模式] {mode_str}")

    # ---------- 1. 正常问答：MySQL 索引优化 ----------
    q1 = "MySQL 索引怎么优化"
    print(f"\n[问题] {q1}")
    r1 = qa_service.answer(kb.id, q1)
    if r1.error:
        print(f"  [错误] {r1.error}")
    elif r1.refused:
        print("【拒答】" + r1.answer)
    else:
        print("【回答】" + r1.answer)
        print(f"[引用] {len(r1.sources)} 条：")
        for s in r1.sources:
            print(f"  [{s['ref_index']}] {s['file_name']} score={s['score']:.4f} chunk_id={s['chunk_id']}")

    # ---------- 2. 跨域问答：FAISS 归一化 ----------
    q2 = "FAISS 为什么要做归一化"
    print(f"\n[问题] {q2}")
    r2 = qa_service.answer(kb.id, q2)
    if r2.error:
        print(f"  [错误] {r2.error}")
    elif r2.refused:
        print("【拒答】" + r2.answer)
    else:
        print("【回答】" + r2.answer)
        print(f"[引用] {len(r2.sources)} 条：")
        for s in r2.sources:
            print(f"  [{s['ref_index']}] {s['file_name']} score={s['score']:.4f}")

    # ---------- 3. 无关问题：应拒答 ----------
    q3 = "今天天气怎么样"
    print(f"\n[问题] {q3}")
    r3 = qa_service.answer(kb.id, q3)
    if r3.refused:
        print("【拒答】" + r3.answer)
    else:
        print("【回答】" + r3.answer)

    # ---------- 校验 ----------
    checks = []
    checks.append((not r1.refused and len(r1.sources) >= 1,
                   "MySQL 问题正常回答且有引用",
                   f"refused={r1.refused}, refs={len(r1.sources)}"))
    top1_name = r1.sources[0]["file_name"] if r1.sources else None
    checks.append((top1_name == "mysql_index.md",
                   "MySQL 问题 Top1 引用来源为 mysql_index.md",
                   f"实际={top1_name}"))
    checks.append((not r2.refused,
                   "FAISS 问题有答案（有引用）",
                   f"refused={r2.refused}"))
    checks.append((r3.refused,
                   "无关问题正确拒答",
                   f"refused={r3.refused}"))

    print("\n[校验]")
    all_ok = True
    for ok, desc, detail in checks:
        mark = "✓" if ok else "✗"
        print(f"  {mark} {desc}（{detail}）")
        if not ok:
            all_ok = False

    if all_ok:
        print("PASS：检索 → Prompt 拼装 → LLM 生成 → 引用抽取 → 拒答识别，生成层闭环通过")
        return 0
    else:
        print("FAIL：存在未通过项")
        return 1


if __name__ == "__main__":
    use_real = "--real" in sys.argv
    sys.exit(main(use_real=use_real))
