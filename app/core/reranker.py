#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重排模型单例：bge-reranker-base。

对融合后的候选做交叉编码精排，取 Top-N 送进 Prompt。
关掉（RERANK_ENABLED=false）时退化为"按原顺序截断"，方便做对比实验。

bge-reranker-base 直接 predict 出来的是 raw logit（可正可负，0 附近代表"介于相关/不相关"），
不能直接拿来和 0~1 的阈值比。这里统一过一层 sigmoid 映射到 [0, 1] 的相关性概率：
0.3 ≈ logit -0.85（弱相关边界）、0.5 ≈ logit 0（两可）、0.7+ ≈ logit 0.85（强相关）。
排序顺序不变（sigmoid 单调），但阈值终于有了物理意义。
"""
from typing import List, Optional, Tuple

import numpy as np

from app.core.config import settings
from app.core.embedding import pick_device


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


class Reranker:
    def __init__(self):
        self.model = None  # 懒加载
        self.enabled = settings.RERANK_ENABLED

    def _ensure_loaded(self) -> None:
        if self.model is not None:
            return
        from pathlib import Path
        from sentence_transformers import CrossEncoder

        target = settings.RERANK_MODEL_PATH
        if not Path(target).exists():
            print(
                f"[重排] 首次使用需下载模型 {target}（约 1.1GB），"
                f"下载源：{settings.HF_ENDPOINT or 'HuggingFace 官方'}，请耐心等待"
            )
        self.model = CrossEncoder(
            target, device=pick_device(settings.EMBED_DEVICE)
        )
        print("[重排] 模型就绪")

    def rerank(self, query: str, candidates: List[str], top_n: int) -> List[Tuple[int, float]]:
        """按相关性重排，返回 [(候选下标, 概率分)]，按分数降序，长度 = min(top_n, 候选数)。

        关掉重排时返回原顺序的前 top_n 个，分数置 None，由编排层判断是否开启——
        严禁用 0.0 当"重排关闭"的哨兵：0.0 logit 经 sigmoid 恰好是 0.5，是真实有效的边界分数，
        把它当"没开重排"会导致接近阈值的结果展示分错乱、阈值过滤漏掉。
        """
        if not candidates:
            return []
        if not self.enabled:
            return [(i, None) for i in range(min(top_n, len(candidates)))]
        self._ensure_loaded()
        raw = np.asarray(
            self.model.predict([(query, c) for c in candidates]), dtype=np.float32
        )
        probs = _sigmoid(raw)
        order = np.argsort(-probs)
        return [(int(i), float(probs[i])) for i in order[:top_n]]


_reranker: Optional[Reranker] = None


def get_reranker() -> Reranker:
    global _reranker
    if _reranker is None:
        _reranker = Reranker()
    return _reranker
