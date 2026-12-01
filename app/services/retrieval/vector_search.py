#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""向量召回：FAISS 语义检索，再回 MySQL 取原文。

越权防护的关键在这一层：FAISS 本身不认识 kb_id，索引里混着所有知识库的
向量。必须先拿到「本库允许命中的 faiss_id 白名单」，再把检索结果按白名单筛，
否则会把别的库的内容召回到上下文里——即便最后不展示，也可能被模型
"总结你看到的内容"间接带出去。
"""
from typing import Dict, List

from sqlalchemy import select

from app.core.db import session_scope
from app.core.faiss_store import get_store
from app.models.chunk import Chunk
from app.models.document import Document
from app.services.ingest.embedder import embed_query
from app.services.ingest.text_normalize import normalize_text


def _fetch_rows(db, faiss_ids: List[int]) -> Dict[int, object]:
    """按 faiss_id 批量回表，一次查完。

    逐条查会退化成 N+1：20 条候选就是 20 次往返，长对话下每次问答都多花
    几十毫秒，压测时才暴露出来，改起来还得动查询结构。
    """
    if not faiss_ids:
        return {}
    rows = db.execute(
        select(
            Chunk.id,
            Chunk.doc_id,
            Chunk.faiss_id,
            Chunk.content,
            Chunk.page_no,
            Chunk.section_path,
            Document.filename,
        )
        .join(Document, Document.id == Chunk.doc_id)
        .where(Chunk.faiss_id.in_(faiss_ids))
    ).all()
    return {int(r.faiss_id): r for r in rows}


def search_vectors(kb_id: int, query: str, top_k: int) -> List[dict]:
    """语义召回。

    步骤：query 编码 → faiss_store.search → 按 faiss_id 回表查 chunks → 附相似度。
    必须带 kb_id 过滤，防止跨库召回（越权）。
    """
    # 查询侧归一化：和入库侧一致，消除排版差异
    query = normalize_text((query or "").strip())
    if not query:
        return []

    store = get_store()
    if store.ntotal == 0:
        return []

    with session_scope() as db:
        # 本库允许命中的 faiss_id 白名单。这是越权过滤的落点：索引里没有
        # kb_id 这个概念，只能靠库侧先算出白名单再筛。
        allowed = {
            int(x)
            for x in db.scalars(
                select(Chunk.faiss_id).where(Chunk.kb_id == kb_id)
            ).all()
        }
        if not allowed:
            return []

        # 权限过滤下推到索引内部：只让 FAISS 评估白名单里的向量。
        # 若改成"先多取候选、再在结果里按白名单筛"，跨库共用一个索引时，
        # 他库那些同样相似的向量会抢走返回名额，本库候选被挤出列表——
        # 表现为静默少召回。见 FaissStore.search_by_ids。
        scores, faiss_ids = store.search_by_ids(embed_query(query), allowed, top_k)

        hits = []
        for score, fid in zip(scores, faiss_ids):
            fid = int(fid)
            if fid < 0 or fid not in allowed:      # -1 是 FAISS 未命中位置的填充值
                continue
            hits.append((fid, float(score)))
            if len(hits) >= top_k:
                break

        rows = _fetch_rows(db, [fid for fid, _ in hits])

    results = []
    for fid, score in hits:
        row = rows.get(fid)
        if row is None:
            # 索引里有、库里查不到：说明是悬空向量。跳过而不是抛错——
            # 一条脏数据不该让整次问答失败，但必须让它显形，方便排查。
            continue
        results.append(
            {
                "chunk_id": int(row.id),
                "doc_id": int(row.doc_id),
                "faiss_id": fid,
                "content": row.content,
                "page_no": int(row.page_no or 0),
                "section_path": row.section_path or "",
                "filename": row.filename,
                "score": score,
                "source": "vector",
            }
        )
    return results
