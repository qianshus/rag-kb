from typing import List, Dict, Optional
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.faiss_store import faiss_store
from app.core.logger import logger
from app.models.chunk import Chunk
from app.services.ingest.vector_search import vector_search
from app.services.ingest.keyword_search import keyword_search
from app.services.ingest.fusion import reciprocal_rank_fusion
from app.services.ingest.reranker import rerank


def retrieve(
    kb_id: int,
    query: str,
    top_k: Optional[int] = None,
    use_rerank: Optional[bool] = None,
) -> List[Dict]:
    """检索唯一入口：双路召回 → RRF 融合 → 重排 → 阈值过滤 → 拒答判据。

    返回结构：
        [
          {
            "chunk_id": int,
            "kb_id": int,
            "doc_id": int,
            "filename": str,
            "chapter": str,
            "page_no": int,
            "content": str,
            "score": float,            # 最终分（重排后或 RRF 融合分）
            "source": "reranked" | "vector" | "keyword" | "fusion",
            "rank": int,               # 最终排名，1-based
          },
          ...
        ]
    无相关结果时返回空列表（由上层 qa_service 决定是拒答还是空回复）。
    """
    top_k = top_k or settings.TOP_K
    use_rerank = settings.ENABLE_RERANK if use_rerank is None else use_rerank

    # 1) 双路并行召回
    vector_hits = vector_search(kb_id=kb_id, query=query, top_k=settings.VECTOR_TOP_K)
    keyword_hits = keyword_search(kb_id=kb_id, query=query, top_k=settings.KEYWORD_TOP_K)

    # 2) RRF 融合：名次倒数之和，避开两路分数不同量纲
    merged = reciprocal_rank_fusion([vector_hits, keyword_hits], k=settings.RRF_K)

    # 3) 向量路保底：重排前先记下向量路的 Top1，防止重排器对短 query
    #    分数波动把正确答案全砍掉
    vector_top1_raw = vector_hits[0] if vector_hits else None

    # 4) 重排（把融合后的文本对交给跨编码器精排）
    final_hits: List[Dict]
    if use_rerank and merged:
        pairs = [(query, h["content"]) for h in merged]
        rerank_scores = rerank(pairs)
        for h, s in zip(merged, rerank_scores):
            h["rerank_score"] = float(s)
        # 按重排分降序
        merged.sort(key=lambda x: x["rerank_score"], reverse=True)

        # 阈值过滤：低于阈值的丢弃，但做一次向量路保底——
        # 如果重排后全被砍光、而向量路原始 Top1 相似度足够高（真命中），
        # 就把向量 Top1 强制加回来，避免误杀短 query
        kept = [h for h in merged if h["rerank_score"] >= settings.RERANK_THRESHOLD]
        if not kept and vector_top1_raw and vector_top1_raw.get("vector_score", 0) >= settings.VECTOR_FALLBACK_SCORE:
            logger.info(
                "检索 kb=%s 重排后全被阈值过滤，触发向量路保底（Top1 相似度=%.4f）",
                kb_id, vector_top1_raw["vector_score"],
            )
            vector_top1_raw["rerank_score"] = vector_top1_raw["vector_score"]
            vector_top1_raw["score"] = vector_top1_raw["vector_score"]
            vector_top1_raw["source"] = "vector_fallback"
            kept = [vector_top1_raw]

        final_hits = kept[:top_k]
        for h in final_hits:
            h["score"] = h["rerank_score"]
            h["source"] = h.get("source", "reranked")
    else:
        final_hits = merged[:top_k]
        for h in final_hits:
            h["score"] = h.get("rrf_score", h.get("vector_score", 0.0))
            h["source"] = "fusion"

    # 5) 全局拒答闸门：最终 Top1 必须 ≥ GLOBAL_RETRIEVAL_THRESHOLD
    if not final_hits or final_hits[0]["score"] < settings.GLOBAL_RETRIEVAL_THRESHOLD:
        logger.info(
            "检索 kb=%s query=%s 最终 Top1 分数=%.4f < 阈值 %.2f，返回空（触发拒答）",
            kb_id, query[:30],
            final_hits[0]["score"] if final_hits else 0.0,
            settings.GLOBAL_RETRIEVAL_THRESHOLD,
        )
        return []

    # 6) 给每个结果补 rank，方便上层做引用编号
    for i, h in enumerate(final_hits, 1):
        h["rank"] = i

    logger.info(
        "检索 kb=%s query=%s 召回 v=%d k=%d 最终=%d 条 Top1=%.4f 来源=%s",
        kb_id, query[:30],
        len(vector_hits), len(keyword_hits), len(final_hits),
        final_hits[0]["score"], final_hits[0]["source"],
    )
    return final_hits
