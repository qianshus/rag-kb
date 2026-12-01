import re
from typing import List, Dict
from sqlalchemy import text
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.logger import logger


# 中文分词（极简版）：按 2-gram 切词，同时保留原 query 的整词
# 作品集场景不引入 jieba/IK，减少依赖；ngram 全文索引本身就吃 2-gram，所以直接 OR 即可
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")


def _tokenize(text: str) -> List[str]:
    """把 query 切成可用于 ngram 布尔检索的词。

    - 英文/数字：整体保留
    - 中文连续段：做 2-gram（MySQL ngram 默认 2 字一组，正好对齐）
    - 过滤停用字
    """
    stop = {"的", "了", "吗", "呢", "啊", "怎么", "为什么", "如何", "什么", "哪些", "是否", "要", "做", "是", "在", "有", "和", "与"}
    tokens: List[str] = []
    # 英文/数字块
    for m in re.finditer(r"[A-Za-z0-9_]+", text):
        w = m.group(0).lower()
        if len(w) >= 2 and w not in stop:
            tokens.append(w)
    # 中文段：连续中文做 2-gram
    for seg in _CJK_RE.findall(text):
        # 先把长度为 2 的整段（如"索引""优化"）加进去
        for i in range(len(seg) - 1):
            bg = seg[i:i + 2]
            if bg not in stop:
                tokens.append(bg)
        # 长度 >=3 时，再加 3-gram 提高精度
        if len(seg) >= 3:
            for i in range(len(seg) - 2):
                tg = seg[i:i + 3]
                if tg not in stop:
                    tokens.append(tg)
    # 去重保序
    seen = set()
    out = []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def keyword_search(kb_id: int, query: str, top_k: int = 10) -> List[Dict]:
    """基于 MySQL ngram 全文索引的关键词召回。

    - 使用 IN BOOLEAN MODE；词之间空格 = OR（不是 AND），避免
      "为什么""要做"这种功能词导致零召回。
    - 每个词前不加 `+`（强制必含），让全文索引按 BM25 自然打分，
      召回量更大；真正的精排交给后续 RRF + 重排。
    - 返回字段对齐 vector_search：chunk_id / content / 基础元信息 + keyword_score
    """
    if not query.strip():
        return []

    tokens = _tokenize(query)
    if not tokens:
        return []

    # 空格分隔 = OR 模式；不做 +强制，给 RRF 更多候选
    search_expr = " ".join(tokens)

    sql = text(
        """
        SELECT
            c.chunk_id,
            c.kb_id,
            c.doc_id,
            c.chapter,
            c.page_no,
            c.content,
            c.token_count,
            d.filename,
            MATCH(c.content, c.chapter) AGAINST(:expr IN BOOLEAN MODE) AS kw_score
        FROM chunks c
        JOIN documents d ON d.doc_id = c.doc_id
        WHERE c.kb_id = :kb_id
          AND d.status = 'indexed'
          AND MATCH(c.content, c.chapter) AGAINST(:expr IN BOOLEAN MODE) > 0
        ORDER BY kw_score DESC
        LIMIT :top_k
        """
    )

    db = SessionLocal()
    try:
        rows = db.execute(
            sql,
            {"kb_id": kb_id, "expr": search_expr, "top_k": top_k},
        ).fetchall()
    except Exception as e:
        logger.warning("关键词检索失败 kb=%s expr=%s err=%s", kb_id, search_expr, e)
        return []
    finally:
        db.close()

    results = []
    for r in rows:
        results.append({
            "chunk_id": r.chunk_id,
            "kb_id": r.kb_id,
            "doc_id": r.doc_id,
            "filename": r.filename,
            "chapter": r.chapter or "",
            "page_no": r.page_no or 0,
            "content": r.content,
            "token_count": r.token_count or 0,
            "keyword_score": float(r.kw_score),
            "source": "keyword",
        })

    logger.info(
        "关键词检索 kb=%s tokens=%s 命中=%d",
        kb_id, tokens, len(results),
    )
    return results
