#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""嵌入模型单例：BGE-M3，输出 1024 维。

模型只在进程内加载一次；8G 显存有限，不要在请求里 new 模型。
"""
from typing import List, Optional

import numpy as np

from app.core.config import settings


def pick_device(prefer: str) -> str:
    """请求 cuda 但不可用时回退 cpu，避免直接抛错。"""
    if prefer and prefer.startswith("cuda"):
        try:
            import torch
            if not torch.cuda.is_available():
                return "cpu"
        except Exception:
            return "cpu"
    return prefer or "cpu"


class Embedder:
    def __init__(self):
        self.model = None  # 懒加载，首次 encode 时才载入显存
        self.dim = settings.EMBED_DIM

    def _ensure_loaded(self) -> None:
        if self.model is not None:
            return
        from pathlib import Path
        from sentence_transformers import SentenceTransformer

        target = settings.EMBED_MODEL_PATH
        if Path(target).exists():
            print(f"[嵌入] 从本地目录加载：{target}")
        else:
            # 首次运行会联网下载约 2.3GB，期间控制台没有输出是正常的，别中断
            print(
                f"[嵌入] 首次使用需下载模型 {target}（约 2.3GB）\n"
                f"       下载源：{settings.HF_ENDPOINT or 'HuggingFace 官方'}\n"
                f"       缓存到：{settings.HF_HOME}\n"
                f"       下载期间无输出属正常现象，请耐心等待，不要中断"
            )
        self.model = SentenceTransformer(
            target, device=pick_device(settings.EMBED_DEVICE)
        )
        print(f"[嵌入] 模型就绪，输出维度 {self.dim}")

    def encode(self, texts: List[str]) -> np.ndarray:
        """文本 → L2 归一化向量 (n, 1024) float32。

        归一化写在这里而不是交给调用方，避免哪一处漏掉，导致内积不再是余弦相似度。
        """
        self._ensure_loaded()
        vectors = self.model.encode(
            texts,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.ascontiguousarray(vectors.astype(np.float32))

    def encode_one(self, text: str) -> np.ndarray:
        return self.encode([text])[0]


_embedder: Optional[Embedder] = None


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        _embedder = Embedder()
    return _embedder
