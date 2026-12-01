#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""向量化：调 core 的嵌入模型单例，批量编码。

禁止在此处 new 模型实例：8G 显存要留给错峰加载，每条请求重建模型必然爆显存。
"""
from typing import List

import numpy as np

from app.core.config import settings
from app.core.embedding import get_embedder
from app.core.exceptions import AppError

# 分批大小：单批 32 条是 8G 显存下的稳妥值，再大容易在长文本上冲高峰值
EMBED_BATCH_SIZE = 32


def _l2_normalize(vectors: np.ndarray) -> np.ndarray:
    """L2 归一化。内积要等价于余弦相似度，这一步不能省。"""
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms[norms == 0] = 1.0          # 全零向量不能做除数
    return (vectors / norms).astype(np.float32)


def embed_chunks(texts: List[str]) -> np.ndarray:
    """批量编码，返回 (n, 1024) float32 且已 L2 归一化。"""
    if not texts:
        return np.zeros((0, settings.EMBED_DIM), dtype=np.float32)

    embedder = get_embedder()
    batches = []
    for start in range(0, len(texts), EMBED_BATCH_SIZE):
        batch = texts[start: start + EMBED_BATCH_SIZE]
        batches.append(np.asarray(embedder.encode(batch), dtype=np.float32))
    vectors = np.vstack(batches).astype(np.float32)

    if vectors.shape[1] != settings.EMBED_DIM:
        raise AppError(
            f"嵌入维度 {vectors.shape[1]} 与配置 {settings.EMBED_DIM} 不符，请检查嵌入模型"
        )
    # encode 内部已归一化，这里再算一次：防上游换实现时静默丢失归一化，
    # 那种错误不会报错，只会让检索排序整体错乱，事后极难定位。
    return _l2_normalize(vectors)


def embed_query(text: str) -> np.ndarray:
    """查询向量，与入库同一套编码与归一化逻辑。返回 (1024,) float32。"""
    return embed_chunks([text or ""])[0]
