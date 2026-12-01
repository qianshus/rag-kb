"""混合检索：双路召回 → RRF 融合 → 重排 → 拼装。"""
from app.services.retrieval.retriever import retrieve, rewrite_query

__all__ = ["retrieve", "rewrite_query"]
