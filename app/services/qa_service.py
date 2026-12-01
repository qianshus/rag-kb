#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""QA Service：生成层唯一入口。

用法：
    from app.services import qa_service
    result = qa_service.answer(kb_id=1, question="...")
    print(result.answer, result.sources)

    for ev in qa_service.answer_stream(kb_id=1, question="..."):
        if ev["type"] == "delta":
            print(ev["text"], end="")
"""
import logging
import re
from dataclasses import dataclass, field
from typing import List, Iterator, Dict, Any

from app.core.config import settings
from app.services.retrieval import retrieve as retrieve_chunks
from app.services.llm import get_llm
from app.services.llm.prompt import (
    REFUSAL_MESSAGE,
    build_messages,
    extract_citations,
    is_refusal,
)

logger = logging.getLogger(__name__)


def _normalize_contexts(raw: List[dict]) -> List[dict]:
    """把 retrieval 返回的字段统一成 prompt/引用抽取使用的形状。"""
    out = []
    for c in raw or []:
        out.append({
            "chunk_id": c.get("chunk_id"),
            "faiss_id": c.get("faiss_id"),
            "doc_id": c.get("doc_id"),
            "file_name": c.get("filename"),
            "section": c.get("section_path") or c.get("section") or "",
            "page": c.get("page_no"),
            "content": c.get("content", ""),
            "score": c.get("rerank_score") or c.get("vector_score") or c.get("rrf_score") or 0.0,
            "matched_by": c.get("matched_by"),
        })
    return out


# ---------- 忠实度校验（无 LLM 版，纯统计） ----------
# 思路：忠实度 = 回答中"关键断言"有多大比例能在引用片段里找到原文支撑。
# 不依赖 LLM-as-Judge（慢 + 费钱），用关键词覆盖率做近似：
#   1. 提取回答里 2 字及以上的中文词、英文词、数字实体；
#   2. 去掉疑问词、停用词；
#   3. 统计这些词在"被引用的chunk原文"里出现的比例。
# 这个指标是近似的（中文没有分词，靠字符级），但能显著识别"回答里凭空冒出了
# 引用里完全没有的术语/数字"这种明显幻觉，作品集演示足够用。
_FACT_STOPWORDS = {
    "我们", "你们", "他们", "这个", "那个", "这样", "那样", "可以", "能够",
    "需要", "应该", "因为", "所以", "如果", "但是", "然后", "以及", "并且",
    "一个", "一种", "这个", "那个", "进行", "使用", "通过", "根据", "按照",
    "什么", "怎么", "如何", "为什么", "哪里", "哪个", "哪些", "多少",
    "回答", "根据", "资料", "参考", "文档", "知识库", "提到", "指出", "说明",
    "如下", "以下", "上面", "下面", "可能", "大约", "大概", "一般", "通常",
}
# 提取"事实词"：中文 2~6 字词、英文/数字术语、版本号
_FACT_RE = re.compile(
    r"[\u4e00-\u9fff]{2,6}"
    r"|[A-Za-z][A-Za-z0-9_\-]{1,30}"
    r"|\d+(?:\.\d+)+"
)


def compute_faithfulness(answer: str, cited_contexts: List[dict]) -> Dict[str, Any]:
    """计算忠实度指标。返回：
        total_facts    —— 从回答中提取的事实词数
        supported      —— 被引用上下文覆盖的事实词数
        coverage_ratio —— 覆盖率 0~1
        hallucinated_terms —— 疑似凭空出现的词（在回答里出现但所有引用里都找不到）
    覆盖率 < 0.4 认为存在明显幻觉，应拒答或警告。
    """
    text = (answer or "").strip()
    if not text or not cited_contexts:
        return {"total_facts": 0, "supported": 0, "coverage_ratio": 0.0,
                "hallucinated_terms": []}

    # 合并所有被引用 chunk 的原文（归一化后）
    cited_text = ""
    for ctx in cited_contexts:
        cited_text += (ctx.get("content", "") or "").lower() + "\n"
    cited_text = cited_text.lower()

    facts = []
    seen = set()
    for m in _FACT_RE.findall(text):
        m_norm = m.lower()
        if m_norm in seen or m_norm in _FACT_STOPWORDS:
            continue
        if len(m_norm) < 2:
            continue
        seen.add(m_norm)
        facts.append(m_norm)

    supported = 0
    hallucinated = []
    for w in facts:
        if w in cited_text:
            supported += 1
        else:
            hallucinated.append(w)

    ratio = supported / len(facts) if facts else 0.0
    return {
        "total_facts": len(facts),
        "supported": supported,
        "coverage_ratio": round(ratio, 3),
        "hallucinated_terms": hallucinated[:10],  # 最多返回前 10 个
    }


@dataclass
class AnswerResult:
    """生成层一次性返回的完整结果。"""
    answer: str
    sources: List[dict] = field(default_factory=list)
    refused: bool = False
    retrieval_contexts: List[dict] = field(default_factory=list)
    error: str | None = None
    faithfulness: Dict[str, Any] = field(default_factory=dict)


# ---------- 一次性回答 ----------
def answer(
    kb_id: int,
    question: str,
    history: List[dict] = None,
    top_k: int = None,
) -> AnswerResult:
    """检索 → 拼 prompt → 调 LLM → 抽引用 → 判拒答 → 忠实度校验。"""
    raw_contexts = retrieve_chunks(kb_id=kb_id, query=question, top_k=top_k, history=history)
    contexts = _normalize_contexts(raw_contexts)

    # 闸门1：检索全空，直接拒答，不消耗 token
    if not contexts:
        logger.info("QA 拒答（检索空）：kb=%s query=%s", kb_id, question[:50])
        return AnswerResult(answer=REFUSAL_MESSAGE, sources=[], refused=True,
                            retrieval_contexts=[])

    llm = get_llm()
    messages = build_messages(question, contexts, history=history)
    try:
        text = llm.chat(messages)
    except Exception as e:
        logger.error("LLM 调用失败：%s", e)
        return AnswerResult(answer="", sources=[], refused=False, error=str(e),
                            retrieval_contexts=contexts)

    # 抽引用（先抽，再判拒答，避免合法回答因引用位置被误杀）
    sources = extract_citations(text, contexts)

    # 闸门2：模型自身拒答
    if is_refusal(text):
        logger.info("QA 拒答（模型自判）：kb=%s", kb_id)
        return AnswerResult(answer=REFUSAL_MESSAGE, sources=[], refused=True,
                            retrieval_contexts=contexts)

    # 闸门3：引用校验——模型答了但一个引用都没标，视为幻觉，降级拒答
    if not sources:
        logger.warning("QA 拒答（无引用）：疑似幻觉，kb=%s", kb_id)
        return AnswerResult(answer=REFUSAL_MESSAGE, sources=[], refused=True,
                            retrieval_contexts=contexts)

    # 闸门4：忠实度校验——引用有了但答案里大量事实词在引用原文里找不到
    cited_ctxs = [s.get("context", {}) for s in sources if s.get("context")]
    faith = compute_faithfulness(text, cited_ctxs)
    if faith["total_facts"] >= 8 and faith["coverage_ratio"] < 0.4:
        logger.warning(
            "QA 忠实度过低 coverage=%.2f, hallucinated=%s，降级拒答",
            faith["coverage_ratio"], faith["hallucinated_terms"][:5],
        )
        return AnswerResult(
            answer=REFUSAL_MESSAGE, sources=[], refused=True,
            retrieval_contexts=contexts, faithfulness=faith,
        )

    return AnswerResult(
        answer=text,
        sources=sources,
        refused=False,
        retrieval_contexts=contexts,
        faithfulness=faith,
    )


# ---------- 流式回答（给 SSE 接口用） ----------
def answer_stream(
    kb_id: int,
    question: str,
    history: List[dict] = None,
    top_k: int = None,
) -> Iterator[Dict[str, Any]]:
    """流式生成。yield 的事件类型：
        {"type":"contexts", "contexts":[...]}                              -- 检索完成
        {"type":"delta",    "text":"..."}                                  -- 文本增量
        {"type":"done",     "refused":bool, "answer":str, "sources":[...],
                          "faithfulness":{...}}                            -- 结束
        {"type":"error",    "msg":"..."}                                   -- 异常
    """
    raw_contexts = retrieve_chunks(kb_id=kb_id, query=question, top_k=top_k, history=history)
    contexts = _normalize_contexts(raw_contexts)

    if not contexts:
        yield {"type": "done", "refused": True, "answer": REFUSAL_MESSAGE, "sources": [],
               "faithfulness": {}}
        return

    llm = get_llm()
    messages = build_messages(question, contexts, history=history)

    # 先把检索到的来源推给前端，前端可在生成过程中展示"参考来源"
    yield {"type": "contexts", "contexts": contexts}

    buf = ""
    try:
        for piece in llm.stream_chat(messages):
            buf += piece
            yield {"type": "delta", "text": piece}
    except Exception as e:
        logger.error("LLM 流式调用失败：%s", e)
        yield {"type": "error", "msg": str(e)}
        return

    # 流完之后，判拒答 + 抽引用 + 忠实度
    if is_refusal(buf):
        yield {"type": "done", "refused": True, "answer": REFUSAL_MESSAGE, "sources": [],
               "faithfulness": {}}
        return

    sources = extract_citations(buf, contexts)
    if not sources:
        yield {"type": "done", "refused": True, "answer": REFUSAL_MESSAGE, "sources": [],
               "faithfulness": {}}
        return

    cited_ctxs = [s.get("context", {}) for s in sources if s.get("context")]
    faith = compute_faithfulness(buf, cited_ctxs)
    if faith["total_facts"] >= 8 and faith["coverage_ratio"] < 0.4:
        logger.warning(
            "QA 忠实度过低 coverage=%.2f，流式降级拒答", faith["coverage_ratio"],
        )
        yield {"type": "done", "refused": True, "answer": REFUSAL_MESSAGE, "sources": [],
               "faithfulness": faith}
        return

    yield {"type": "done", "refused": False, "answer": buf, "sources": sources,
           "faithfulness": faith}
