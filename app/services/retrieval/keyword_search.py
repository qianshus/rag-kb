#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""关键词召回：MySQL ngram 全文索引，替代 Elasticsearch。

依赖 MySQL 的 ngram_token_size（默认 2）。中文短词不准时先查这个参数。
"""
import logging
import re
from typing import List

from sqlalchemy import text

from app.core.db import session_scope
from app.services.ingest.text_normalize import normalize_text, expand_query

logger = logging.getLogger(__name__)

# 分隔符同时要承担"清洗 BOOLEAN MODE 语法字符"的职责：+ - ~ ( ) " @ * 这些
# 在 BOOLEAN MODE 里有保留含义，留在词里会被当运算符解析。最典型的是
# 搜 "BGE-M3"：不切开就会被读成「必须含 BGE 且排除 M3」，召回直接跑偏。
_SPLIT_RE = re.compile(
    r"[\s,，。、；;：:！!？?（）()\[\]【】《》<>\"'“”‘’\-—_/\\|~`@#$%^&*+=]+"
)

# 极简停用词：这些词在问句里不带实体信息，留着只会把噪音块拉进候选池。
# 注意：不要删"为什么/什么/如何"这类疑问词——它们是 question-answer 配对的关键信号，
# BGE-M3 与 bge-reranker-base 都是在真实自然语料上训出来的，把疑问词去掉会让
# 陈述句块（"归一化的作用是…"）和疑问句（"为什么要归一化？"）的相似度被拉高，
# 真正的答案反而被交叉编码器误判为不相关，表现为"有答案却被拒答"。
_STOPWORDS = {
    "帮我", "一下", "以及", "还有", "是否", "可以", "需要", "应该",
    "请问", "告诉",
}


def build_boolean_query(query: str) -> str:
    """把自然语言问句拆成 BOOLEAN MODE 可用的词串。

    必须拆成独立词再拼回。把整句连着塞进 AGAINST 时，ngram 会把它当成一个
    短语，要求原文里出现连续的这几个字——问"向量归一化"而原文写"向量必须
    先做 L2 归一化"，中间隔了别的字，结果 0 条。拆开之后每个词单独参与匹配，
    召回才出得来。

    这里刻意不给词加 +（不强制全部命中）：关键词路负责高召回，精确性交给
    后面的 RRF 融合与重排去收敛，两头都收紧反而会一起漏。
    """
    tokens = []
    for part in _SPLIT_RE.split(query or ""):
        if not part or part in _STOPWORDS:
            continue
        # 单个汉字切不出 2-gram（ngram_token_size=2），命中率极低且全是噪音
        if len(part) == 1 and "\u4e00" <= part <= "\u9fff":
            continue
        tokens.append(part)
    return " ".join(tokens)


def search_keywords(kb_id: int, query: str, top_k: int) -> List[dict]:
    """字面召回：MATCH(content) AGAINST(拆词 IN BOOLEAN MODE)，带 kb_id 过滤。

    返回的 score 是 BM25 相关度，量纲与向量相似度完全不同，不能直接相加；
    它只与"名次"一起交给 RRF 使用。
    """
    # 查询侧归一化：和入库侧走同一套标准，消除字间距/全角半角差异
    query_norm = normalize_text(query or "")
    # 同义词扩展：把"手机号"扩成"电话"、"毕业院校"扩成"学校"，换词也能命中
    query_expanded = expand_query(query_norm)
    matched = build_boolean_query(query_expanded)
    if not matched:
        # 拆词结果为空 = 关键词路必然 0 条。原因通常是问题里全是停用词或单字，
        # 单独记一条，避免把"查询侧被清空"误判成"索引没建"。
        logger.info("关键词召回跳过 kb=%s：拆词为空（原始问题=%r）", kb_id, query)
        return []

    sql = text(
        """
        SELECT c.id AS chunk_id, c.doc_id, c.faiss_id, c.content,
               c.page_no, c.section_path, d.filename,
               MATCH(c.content) AGAINST(:q IN BOOLEAN MODE) AS score
        FROM chunks c
        JOIN documents d ON d.id = c.doc_id
        WHERE c.kb_id = :kb_id
          AND MATCH(c.content) AGAINST(:q IN BOOLEAN MODE)
        ORDER BY score DESC
        LIMIT :k
        """
    )
    with session_scope() as db:
        rows = db.execute(
            sql, {"q": matched, "kb_id": kb_id, "k": int(top_k)}
        ).mappings().all()

    # 把实际发出去的 BOOLEAN 串和命中数一起记下来：出现"向量有、关键词 0"时，
    # 一眼就能区分是拆词被清空、还是 ngram 索引没生效。
    logger.info("关键词召回 kb=%s：%s 条（boolean=%r）", kb_id, len(rows), matched)

    return [
        {
            "chunk_id": int(r["chunk_id"]),
            "doc_id": int(r["doc_id"]),
            "faiss_id": int(r["faiss_id"]),
            "content": r["content"],
            "page_no": int(r["page_no"] or 0),
            "section_path": r["section_path"] or "",
            "filename": r["filename"],
            "score": float(r["score"] or 0.0),
            "source": "keyword",
        }
        for r in rows
    ]
