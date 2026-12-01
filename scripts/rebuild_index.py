#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""索引类型迁移：Flat → HNSW（数据量超过 5 万条后执行）。

关键：
- 迁移后 **faiss_id 完全不变**（MySQL 的映射关系无需改动，业务层零修改）；
- 迁移时保留 IndexIDMap2 外壳（业务层一直通过它做自定义 id 检索）；
- 原子写入：先写 .tmp 再替换，迁移失败不破坏原索引。

用法：
    python scripts/rebuild_index.py              # 自动判断是否需要迁移
    python scripts/rebuild_index.py --force      # 强制重建（碎片回收）
    python scripts/rebuild_index.py --to ivf     # 迁移到 IVF（100 万+条用）
"""
import argparse
import os
import sys
from pathlib import Path

import faiss
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import settings  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
import logging  # noqa: E402

setup_logging(level="INFO")
log = logging.getLogger("rebuild")

VECTOR_DIM = settings.EMBED_DIM
INDEX_PATH = settings.FAISS_INDEX_PATH


def _load_with_idmap():
    """加载索引并确保外层是 IDMap2；返回 (index, id_array, vectors)。"""
    index = faiss.read_index(INDEX_PATH)
    if not isinstance(index, faiss.IndexIDMap2):
        raise RuntimeError(
            f"当前索引不是 IDMap2 包装（实际 {type(index).__name__}），"
            f"请先执行 reconcile 确保索引格式正确"
        )
    ntotal = index.ntotal
    if ntotal == 0:
        return index, np.zeros(0, dtype=np.int64), np.zeros((0, VECTOR_DIM), dtype=np.float32)
    ids = faiss.vector_to_array(index.id_map).astype(np.int64)
    # 用 reconstruct 逐条取（支持任意底层类型）
    vectors = np.vstack([index.reconstruct(int(i)) for i in ids]).astype(np.float32)
    faiss.normalize_L2(vectors)
    return index, ids, vectors


def _atomic_write(new_index: faiss.Index):
    """原子写入：tmp → fsync → replace。"""
    tmp = INDEX_PATH + ".tmp"
    faiss.write_index(new_index, tmp)
    with open(tmp, "rb") as fp:
        os.fsync(fp.fileno())
    os.replace(tmp, INDEX_PATH)


def rebuild_hnsw(m: int = 32, ef_construction: int = 200, ef_search: int = 64, force: bool = False):
    if not os.path.exists(INDEX_PATH):
        log.error("索引文件不存在：%s", INDEX_PATH)
        return False
    old_index, ids, vectors = _load_with_idmap()
    ntotal = len(vectors)

    if ntotal == 0:
        log.warning("索引为空，无需迁移")
        return False
    if not force and ntotal <= 50000:
        log.info("当前仅 %d 条，未到 5 万阈值，Flat 索引更快更准，无需迁移（加 --force 可强制）", ntotal)
        return False
    log.info("加载旧索引共 %d 条，开始构建 HNSW（M=%d, efConstruction=%d）...", ntotal, m, ef_construction)

    base = faiss.IndexHNSWFlat(VECTOR_DIM, m, faiss.METRIC_INNER_PRODUCT)
    base.hnsw.efConstruction = ef_construction
    base.hnsw.efSearch = ef_search
    new_index = faiss.IndexIDMap2(base)
    new_index.add_with_ids(vectors, ids)
    # efSearch 已在包装前设到 base（base.hnsw.efSearch）。IndexIDMap2 是包装层，
    # 没有 .hnsw 属性，若在此写 new_index.hnsw.efSearch 会抛 AttributeError，
    # 导致迁移在最后一步失败。

    _atomic_write(new_index)
    log.info("✅ HNSW 迁移完成，ntotal=%d，efSearch=%d", new_index.ntotal, ef_search)
    return True


def rebuild_flat(force: bool = False):
    """回退到 Flat（一般用于调试/精确重排对比实验）。"""
    if not os.path.exists(INDEX_PATH):
        log.error("索引文件不存在：%s", INDEX_PATH)
        return False
    _, ids, vectors = _load_with_idmap()
    ntotal = len(vectors)
    if ntotal == 0:
        return False
    base = faiss.IndexFlatIP(VECTOR_DIM)
    new_index = faiss.IndexIDMap2(base)
    new_index.add_with_ids(vectors, ids)
    _atomic_write(new_index)
    log.info("✅ 已回退为 Flat 索引，ntotal=%d", new_index.ntotal)
    return True


def rebuild_ivf(nlist: int = 1024, nprobe: int = 32):
    """100 万条以上再用：IVF 内存占用更小，需要先训练聚类中心。"""
    if not os.path.exists(INDEX_PATH):
        log.error("索引文件不存在：%s", INDEX_PATH)
        return False
    _, ids, vectors = _load_with_idmap()
    ntotal = len(vectors)
    if ntotal < nlist * 30:
        log.error("IVF 需要至少 nlist*30=%d 条向量训练，当前只有 %d 条", nlist * 30, ntotal)
        return False
    log.info("训练 IVF 聚类中心（nlist=%d）...", nlist)
    quantizer = faiss.IndexFlatIP(VECTOR_DIM)
    base = faiss.IndexIVFFlat(quantizer, VECTOR_DIM, nlist, faiss.METRIC_INNER_PRODUCT)
    base.train(vectors)
    base.nprobe = nprobe          # 设在 base 上；IndexIDMap2 包装层没有 .nprobe 属性
    new_index = faiss.IndexIDMap2(base)
    new_index.add_with_ids(vectors, ids)
    _atomic_write(new_index)
    log.info("✅ IVF 迁移完成，ntotal=%d, nprobe=%d", new_index.ntotal, nprobe)
    return True


def main():
    parser = argparse.ArgumentParser(description="FAISS 索引迁移工具")
    parser.add_argument("--to", choices=["hnsw", "flat", "ivf"], default="hnsw",
                        help="目标索引类型（默认 hnsw）")
    parser.add_argument("--force", action="store_true", help="强制重建（不到阈值也迁）")
    parser.add_argument("--m", type=int, default=32, help="HNSW M 参数（默认32）")
    parser.add_argument("--ef-search", type=int, default=64, help="efSearch（默认64，越大越准越慢）")
    parser.add_argument("--nlist", type=int, default=1024, help="IVF 聚类中心数")
    args = parser.parse_args()

    if args.to == "hnsw":
        rebuild_hnsw(m=args.m, ef_search=args.ef_search, force=args.force)
    elif args.to == "flat":
        rebuild_flat(force=args.force)
    elif args.to == "ivf":
        rebuild_ivf(nlist=args.nlist)


if __name__ == "__main__":
    main()
