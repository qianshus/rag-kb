#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""初始化空的 FAISS 向量索引，并验证维度为 1024。

独立自包含脚本，不依赖 app.core，环境装好后可直接运行：
    python scripts/init_faiss.py

用 IndexIDMap2 包装 IndexFlatIP：自定义 id 与 MySQL chunks.faiss_id 一一对应，
删除文档时按 id 精确删向量，其余 id 不会重排。
"""
import os
import sys
from pathlib import Path

import faiss
import numpy as np

VECTOR_DIM = 1024                                   # BGE-M3 固定输出维度
# 锚定到项目根目录，保证与 app 里 settings.FAISS_INDEX_PATH 指向同一个文件，
# 不会因为"从哪个目录执行"而读写到两份索引。
PROJECT_ROOT = Path(__file__).resolve().parent.parent
INDEX_PATH = str(PROJECT_ROOT / "data" / "faiss_index.bin")   # 与 .env 里的 FAISS_INDEX_PATH 一致


def load_or_init_index(path: str = INDEX_PATH, dim: int = VECTOR_DIM):
    """索引文件存在就加载，不存在则初始化空的 IDMap2 + IndexFlatIP。"""
    if os.path.exists(path):
        index = faiss.read_index(path)
        # 防御校验：维度不符直接退出，避免后续检索全错却看不出来
        if index.d != dim:
            sys.exit(f"[错误] 索引维度 {index.d} 与预期 {dim} 不符，请删除旧索引后重建")
        print(f"[OK] 加载已有索引，当前向量数：{index.ntotal}，维度：{index.d}")
        return index

    index = faiss.IndexIDMap2(faiss.IndexFlatIP(dim))   # 内积模式，必须配合向量 L2 归一化
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    faiss.write_index(index, path)
    print(f"[OK] 初始化空索引成功，维度：{dim}，类型：IDMap2(FlatIP)，路径：{path}")
    return index


def self_test(index) -> None:
    """写入 → 检索 → 按 id 删除，确认索引真的可用（不依赖数据库）。"""
    rng = np.random.default_rng(42)
    vectors = rng.random((5, VECTOR_DIM)).astype(np.float32)
    faiss.normalize_L2(vectors)          # 关键：归一化后内积 = 余弦相似度

    base = index.ntotal
    ids = np.arange(base, base + 5, dtype=np.int64)
    index.add_with_ids(vectors, ids)     # IDMap2 必须用 add_with_ids 指定自定义 id
    assert index.ntotal == base + 5, "写入后数量不对"

    query = vectors[2:3].copy()          # 拿第 3 条向量去查，Top1 应该命中它自己
    scores, got = index.search(query, 3)
    assert got[0][0] == base + 2, f"Top1 未命中自身，得到 id={got[0][0]}"
    assert scores[0][0] > 0.99, f"自相似度仅 {scores[0][0]:.4f}，可能漏了归一化"

    # 顺手验证"按 id 删除"真的生效——这是选 IDMap2 而不是纯 Flat 的理由
    index.remove_ids(np.asarray([base + 1], dtype=np.int64))
    assert index.ntotal == base + 4, "remove_ids 未生效"

    print(f"[OK] 自检通过：Top1 id={got[0][0]}，相似度={scores[0][0]:.4f}，删除后剩余 {index.ntotal} 条")


if __name__ == "__main__":
    idx = load_or_init_index()
    self_test(idx)
    print("[提示] 自检只在内存中写入，索引文件本身仍是空的（0 条）")
    print("\n环境验证通过，可以进行下一步。")
