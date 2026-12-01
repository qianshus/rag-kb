#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FAISS 索引 ↔ MySQL 数据库 对账工具。

作品集演示中最常见的"突然答不上来"问题，根源就是两边不一致：
  1. MySQL 里有 chunk 记录但 FAISS 里没向量 → 检索直接召不回；
  2. FAISS 里有悬空向量但 MySQL 已删 → 检索命中后回表 404；
  3. faiss_id 重复 → 撞唯一键，新文档入不了库。

本脚本逐项扫描以上问题，给出修复建议；--fix 模式下自动清理悬空向量
并为缺失向量的 chunk 重新嵌入，让索引与数据库恢复一致。
"""
import argparse
import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import settings  # noqa: E402
from app.core.db import init_db, session_scope  # noqa: E402
from app.core.embedding import get_embedder  # noqa: E402
from app.core.faiss_store import get_store  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.models.chunk import Chunk  # noqa: E402
import numpy as np  # noqa: E402

setup_logging(level="INFO")
log = logging.getLogger("reconcile")


def scan() -> dict:
    """返回对账结果统计。"""
    store = get_store()
    result = {
        "faiss_ntotal": store.ntotal,
        "db_chunk_count": 0,
        "missing_in_faiss": [],   # DB 有但 FAISS 没的 chunk_id
        "orphan_in_faiss": [],    # FAISS 有但 DB 没的 faiss_id
        "duplicate_db_faiss_id": [],
    }

    with session_scope() as db:
        from sqlalchemy import func, select
        db_count = db.scalar(select(func.count()).select_from(Chunk)) or 0
        result["db_chunk_count"] = db_count

        # 1) 查 DB 里所有 faiss_id
        db_rows = db.execute(select(Chunk.id, Chunk.faiss_id, Chunk.content)).all()
        db_faiss_ids = set()
        db_id_to_chunk = {}
        for cid, fid, content in db_rows:
            db_id_to_chunk[cid] = content
            if fid in db_faiss_ids:
                result["duplicate_db_faiss_id"].append(fid)
            db_faiss_ids.add(fid)

        # 2) 查 FAISS 里所有 id
        if store.ntotal > 0:
            import faiss
            faiss_ids = set(int(x) for x in faiss.vector_to_array(store.index.id_map).tolist())
        else:
            faiss_ids = set()

        result["orphan_in_faiss"] = sorted(faiss_ids - db_faiss_ids)
        # 注意：faiss_id=-1 或 NULL 的 chunk 是入库中断遗留的脏数据
        for cid, fid in [(c.id, c.faiss_id) for c in db.query(Chunk).all()]:
            if fid is None or fid < 0 or fid not in faiss_ids:
                result["missing_in_faiss"].append(cid)

    return result


def fix(result: dict) -> None:
    """自动修复：清理悬空向量 → 为缺失 chunk 重新嵌入。"""
    store = get_store()
    embedder = get_embedder()

    # 1) 清悬空向量
    if result["orphan_in_faiss"]:
        log.info("清理 %d 个悬空向量", len(result["orphan_in_faiss"]))
        store.remove(result["orphan_in_faiss"])
        store.save()

    # 2) 为缺失向量的 chunk 重新嵌入
    if result["missing_in_faiss"]:
        log.info("为 %d 个缺失向量的 chunk 重新嵌入", len(result["missing_in_faiss"]))
        with session_scope() as db:
            for cid in result["missing_in_faiss"]:
                chunk = db.get(Chunk, cid)
                if chunk is None:
                    continue
                vec = embedder.encode([chunk.content])[0]
                new_ids = store.add(np.array([vec], dtype=np.float32))
                chunk.faiss_id = new_ids[0]
            db.commit()
        store.save()

    # 3) 重复 faiss_id 是严重问题，需要人工介入（或清理后重新入库该文档）
    if result["duplicate_db_faiss_id"]:
        log.warning("存在 %d 个重复 faiss_id，建议删除对应文档后重新入库：%s",
                    len(result["duplicate_db_faiss_id"]),
                    result["duplicate_db_faiss_id"][:10])


def main():
    parser = argparse.ArgumentParser(description="FAISS ↔ MySQL 对账")
    parser.add_argument("--fix", action="store_true", help="自动修复可处理的不一致")
    args = parser.parse_args()

    init_db()
    result = scan()

    print("===== 对账结果 =====")
    print(f"FAISS 向量数：{result['faiss_ntotal']}")
    print(f"MySQL chunk 数：{result['db_chunk_count']}")
    print(f"DB 有但 FAISS 缺失的 chunk：{len(result['missing_in_faiss'])}")
    print(f"FAISS 有但 DB 缺失的悬空向量：{len(result['orphan_in_faiss'])}")
    print(f"重复 faiss_id：{len(result['duplicate_db_faiss_id'])}")

    if (len(result["missing_in_faiss"]) == 0
            and len(result["orphan_in_faiss"]) == 0
            and len(result["duplicate_db_faiss_id"]) == 0):
        print("\n✅ 索引与数据库完全一致")
        return

    if args.fix:
        print("\n开始自动修复...")
        fix(result)
        print("✅ 修复完成，建议重新运行本脚本确认")
    else:
        print("\n检测到不一致，执行 `python scripts/reconcile_index.py --fix` 自动修复")


if __name__ == "__main__":
    main()
