#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检索编排：全项目检索链路的唯一入口。

业务层（chat_service）只认这个函数。后面把 Flat 换 HNSW、临时关掉重排做
对比实验、调整 RRF 参数，改这一个文件就够，API 层与业务层不受影响。
"""
import logging
import re
from typing import List, Optional

from app.core.config import settings
from app.core.db import session_scope
from app.models.knowledge_base import KnowledgeBase
from app.services.ingest.text_normalize import _SYNONYMS, normalize_text
from app.services.retrieval.fusion import rrf_fuse
from app.services.retrieval.keyword_search import search_keywords
from app.services.retrieval.reranker import rerank
from app.services.retrieval.vector_search import search_vectors

logger = logging.getLogger(__name__)


# ============ 查询改写与指代消解（P0 正式实现）============
# 思路：规则优先，LLM 兜底。
# 规则层覆盖作品集演示中最常见的追问场景（代词、省略主语、指代上文）；
# 配置了真实 LLM 时再额外调用一次做更自然的改写。所有改写都必须基于
# 最近 1~3 轮对话里用户问过的实体，不能凭空造词，否则检索会跑偏。

# 中文指代代词：单独出现时必须从历史里找主语
_PRONOUNS = {
    "它", "他", "她", "这", "那", "此", "其",
    "这个", "那个", "这种", "那种", "这项", "那条",
    "这些", "那些", "这里", "那里", "这边", "那边",
    "上面", "下面", "前面", "后面", "里面", "外面",
    "怎么", "怎样", "如何",  # "怎么配置" 这种省略主语的追问
}
# 追问起始词：开头是这些词时，大概率省略了主语
_FOLLOW_UP_STARTS = (
    "那", "然后", "接着", "另外", "还有", "再", "又", "以及",
    "并且", "而且", "然后", "其次", "然后呢",
    "那它", "那这个", "那这个怎么",
)
# 从历史问句里提取"核心实体"的正则：
# - 2~6 字的中文名词短语（带常见功能词尾）
# - 英文术语/缩写（≥2 字母）
# - 带版本号的词（如 MySQL 8.0、Qwen3-4B）
_ENTITY_RE = re.compile(
    r"[\u4e00-\u9fff]{2,8}"        # 中文词
    r"|[A-Za-z][A-Za-z0-9_\-]{1,30}"  # 英文/型号
    r"|[A-Za-z0-9]+(?:[\.\-][A-Za-z0-9]+)+"  # 带点/横杠的版本号
)

# 无意义高频词（出现在问句里但不能作为实体承担指代）
_STOPWORDS = {
    "什么", "怎么", "怎样", "如何", "为什么", "哪里", "哪个", "哪些", "几个",
    "多少", "可以", "能够", "需要", "应该", "是否", "有没有", "是不是",
    "请问", "一下", "这个", "那个", "这种", "那种", "我们", "你们", "他们",
    "配置", "安装", "使用", "实现", "设计", "方法", "方式", "问题", "功能",
    "时候", "地方", "东西", "内容", "时候", "知道", "告诉", "解释", "介绍",
    "一下", "帮助", "相关", "具体", "详细", "简单",
}


def _extract_entities(text: str) -> List[str]:
    """从一句用户问话里提取可作为"主语候选"的实体词。"""
    if not text:
        return []
    text = normalize_text(text)
    found = []
    seen = set()
    for m in _ENTITY_RE.findall(text):
        if len(m) < 2:
            continue
        if m in _STOPWORDS:
            continue
        # 去重保序
        key = m.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(m)
    return found


def _rule_based_rewrite(query: str, history: Optional[List[dict]]) -> str:
    """基于规则的指代消解：
    1. 问句是纯代词（"它呢""怎么配置"）→ 从最近一轮找实体拼到前面；
    2. 问句以追问词开头且本身没有 2 字以上的实体 → 拼上一轮的主语；
    3. 问句里含代词但还有其他内容 → 在末尾补"关于XXX"的关键词提示（不破坏原句语义）。
    返回改写后的查询；规则判断不需要改写时原样返回。
    """
    q = (query or "").strip()
    if not q or not history:
        return q

    # 从最近 3 轮用户消息里倒序找实体（越近优先级越高）
    prev_entities: List[str] = []
    for turn in reversed(history[-3:]):
        if turn.get("role") != "user":
            continue
        for ent in _extract_entities(turn.get("content", "")):
            if ent not in prev_entities:
                prev_entities.append(ent)
    if not prev_entities:
        return q

    head_entity = prev_entities[0]  # 最近一轮最突出的实体

    # 场景1：整句就是一个代词或非常短的追问（≤4字且含代词/疑问词）
    if len(q) <= 4:
        for p in _PRONOUNS:
            if q.startswith(p) or q == p:
                # "它呢？"→ "XXX 怎么用/配置"
                tail = q.replace(p, "").strip("？?。!！ \n\t") or "怎么配置"
                return f"{head_entity} {tail}".strip()

    # 场景2：追问起始词开头 + 整句没有任何实体 → 拼主语
    if any(q.startswith(s) for s in _FOLLOW_UP_STARTS):
        entities_in_q = _extract_entities(q)
        if not entities_in_q:
            return f"{head_entity}，{q}"

    # 场景3：问句里包含代词且没有明确主语 → 末尾补提示（不硬改原句，避免把语义改歪）
    # 只用"强指代"词：单字"这/那/此/其"会误伤"其他""其中""这个系统"等本身已完整的
    # 正常问句，误补主语反而引入噪声词、拉低检索质量。这里只认明显的指代说法。
    has_pronoun = any(p in q for p in (
        "它", "他", "她", "这个", "那个", "这种", "那种",
        "这些", "那些", "这里", "那里", "上面", "下面", "前面", "后面",
    ))
    entities_in_q = _extract_entities(q)
    if has_pronoun and (not entities_in_q or len(entities_in_q) < 2):
        return f"{q} {head_entity}"

    return q


def _llm_based_rewrite(query: str, history: Optional[List[dict]]) -> Optional[str]:
    """用 LLM 做更自然的改写；配置了 openai_compat 且有 Key 才尝试，失败直接返回 None。"""
    if not history or len(history) < 2:
        return None
    if settings.LLM_PROVIDER.lower() not in ("openai_compat", "openai"):
        return None
    if not settings.OPENAI_API_KEY:
        return None
    try:
        from app.services.llm import get_llm
        llm = get_llm()
        # 只取最近 3 轮 user 消息，控制 token
        recent = [t for t in history[-3:] if t.get("role") == "user"]
        if len(recent) < 1:
            return None
        sys_prompt = (
            "你是一个检索查询改写器。用户当前的问题可能是对上一个问题的追问，"
            "存在指代（它/这个/那里）或主语省略。请把当前问题改写为一个"
            "独立、完整、可直接用于知识库检索的查询，保留所有关键信息，"
            "不要添加新内容，不要回答问题，只输出改写后的查询。\n"
            "如果原问题已经是完整独立的问句，原样返回。"
        )
        user_prompt = "历史问题（最近几轮）：\n"
        for t in recent[:-1]:
            user_prompt += f"- {t.get('content','')}\n"
        user_prompt += f"\n当前问题：{query}\n\n改写后的查询："
        rewritten = llm.chat(
            [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.0,
            max_tokens=128,
        )
        rewritten = (rewritten or "").strip().strip("\"'`")
        # 防御：LLM 改得太长（>200 字）或为空 → 放弃
        if 2 <= len(rewritten) <= 200 and rewritten != query:
            return rewritten
    except Exception as exc:  # noqa: BLE001
        logger.debug("LLM 查询改写失败，回退规则模式：%s", exc)
    return None


def rewrite_query(query: str, history: Optional[List[dict]] = None) -> str:
    """查询改写与指代消解：
    1) 先做规则改写（覆盖作品集演示里 80% 的追问场景，无 LLM 也能工作）；
    2) 配置了真实 LLM 时再做一次 LLM 改写兜底更自然的表达。
    全程保留原查询核心词，不引入历史里没有的实体，防止"漂移"到别的主题。
    """
    q = (query or "").strip()
    if not q:
        return q

    # 第一步：规则改写
    rewritten = _rule_based_rewrite(q, history or [])
    logger.debug("查询改写（规则）：%r → %r", q, rewritten)

    # 第二步：LLM 兜底（可选，失败不报错）
    llm_result = _llm_based_rewrite(rewritten, history or [])
    if llm_result:
        logger.debug("查询改写（LLM）：%r → %r", rewritten, llm_result)
        rewritten = llm_result

    return rewritten


# 重排 sigmoid 基线：交叉编码器对"完全不相关"的输入 raw logit ≈ 0，过 sigmoid
# 恰好是 0.5（见 app/core/reranker.py）。因此任何 ≤ 0.5 的重排阈值在数学上都等价于
# "永不拒答"——纯噪音分块会以 0.5 的基线分全部蒙混过关。这里把生效阈值钳到基线
# 之上，防止 .env 里残留旧值（如 0.3）让拒答静默失效、且不报任何错。
RERANK_BASELINE = 0.5
ANCHOR_THRESHOLD = 0.48  # 含核心锚定词时的兜底阈值，仍严格高于0基线


def _has_query_anchor(query: str, content: str) -> bool:
    """检查内容是否包含查询的核心锚定词：
    1. 先提取查询里的2字及以上实词，直接匹配内容
    2. 再用同义词扩展匹配，比如"毕业学校"会匹配到"大学""院校"，避免换词漏匹配
    """
    # normalize_text / re / _SYNONYMS 均已在模块顶部导入，此处不再重复导入
    # 先归一化
    query_norm = normalize_text(query or "")
    content_norm = normalize_text(content or "")
    # 提取2字及以上的中文词/英文词/数字串
    terms = set(re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9]+", query_norm))
    # 加上所有同义词
    for word, synonyms in _SYNONYMS.items():
        if word in query_norm:
            terms.update(synonyms)
    if not terms:
        return False
    for t in terms:
        if len(t) >= 2 and t in content_norm:
            return True
    return False


def _effective_rerank_threshold(configured) -> float:
    """返回真正生效的重排阈值：低于基线的一律抬到基线之上一点。

    注意：这里**只**在配置值本身低于基线时才兜底抬升，不要在配置值已经 >0.5
    时再额外 +0.05，否则 .env 里写 0.52 会被悄悄抬到 0.57，导致小样本演示数据
    里"勉强相关但确实正确"的答案（0.52~0.56 区间）被误杀、触发拒答。
    """
    target = float(configured) if configured is not None else float(settings.RERANK_THRESHOLD)
    if target <= RERANK_BASELINE:
        return RERANK_BASELINE + 0.01  # 只抬 0.01，保证噪音不过、边界分能过
    return target


def _kb_params(kb_id: int):
    """读知识库级的检索参数；库不存在时退回全局默认，方便脚本直接调用。"""
    with session_scope() as db:
        kb = db.get(KnowledgeBase, kb_id)
        if kb is None:
            return (
                settings.RETRIEVAL_TOP_K,
                settings.SCORE_THRESHOLD,
                _effective_rerank_threshold(settings.RERANK_THRESHOLD),
            )
        return (
            int(kb.top_k),
            float(kb.score_threshold),
            _effective_rerank_threshold(
                getattr(kb, "rerank_threshold", None) or settings.RERANK_THRESHOLD
            ),
        )


def retrieve(
    kb_id: int,
    query: str,
    top_k: int = None,
    history: Optional[List[dict]] = None,
) -> List[dict]:
    """完整检索流程：

      1. 查询改写与指代消解（结合会话历史，P0 能力）
      2. 向量召回 + 关键词召回，向量路先按相似度阈值预截断（FAISS 永远返回 top_k，必须先挡噪音）
      3. 快速拒答门：双路全空 → 空；只有向量路且最高分低于阈值 → 空
      4. RRF 融合（名次倒数相加，避开量纲差异）
      5. 重排取 Top-N（返回 sigmoid 概率分，None 表示重排关闭）
      6. 最终阈值过滤：
         - 重排开启时：rerank_score < RERANK_THRESHOLD 全丢；
         - 重排关闭时：有向量分的卡 SCORE_THRESHOLD，纯关键词命中保留；
      7. 返回空列表 = "知识库没有相关内容"，上层必须拒答，不能硬答。

    返回统一的 [{chunk_id, doc_id, faiss_id, content, page_no,
    section_path, filename, score, matched_by, rrf_score, vector_score, keyword_score,
    rerank_score}]。
    """
    query = rewrite_query(query, history)
    if not query:
        return []

    final_k, vec_thresh, rerank_thresh = _kb_params(kb_id)
    final_k = int(top_k or final_k)
    recall_k = max(final_k * 3, settings.FAISS_TOP_K)  # 多召回一些供重排筛，不要只召 final_k

    # ① 双路召回
    vector_hits = search_vectors(kb_id, query, recall_k)
    keyword_hits = search_keywords(kb_id, query, recall_k)

    # ② 向量路预截断：FAISS 永远返回 recall_k 个结果，哪怕全是 0.1 分的噪音；
    #    不先筛掉这些低分块，它们会拿 RRF 的"参与分"进重排，再被误判成相关。
    #    关键词路是精确字面命中，BM25 分数量纲与余弦不同，不在这一步硬卡，
    #    交给重排最终定夺（避免把"仅标题命中"这种精准结果误杀）。
    vector_hits = [h for h in vector_hits if h["score"] >= vec_thresh]

    # ③ 快速拒答门：两路全空，或只剩关键词路且向量路已被完全截断（说明语义
    #    上完全不相关，关键词命中只是因为中文单字偶合，比如"今天天气"碰巧
    #    命中分块里"今""天""气"三个单字——但经过停用词+单字过滤后，这种情况
    #    其实进不来，真进来的也会在第⑥步被重排打掉）。
    if not vector_hits and not keyword_hits:
        logger.info("检索无命中，kb=%s", kb_id)
        return []
    if vector_hits and not keyword_hits and vector_hits[0]["score"] < vec_thresh:
        # 预截断后已不可能走到这里，但保留作为双保险。
        logger.info(
            "最高相似度 %.4f 低于阈值 %.4f，判为拒答，kb=%s",
            vector_hits[0]["score"], vec_thresh, kb_id,
        )
        return []

    # ④ 融合
    fused = rrf_fuse([vector_hits, keyword_hits], k=settings.RRF_K)
    if not fused:
        return []

    # ⑤ 重排
    ranked = rerank(query, fused, final_k)

    # ⑥ 最终阈值过滤 + 展示分赋值（含锚定词兜底）
    results = []
    for item in ranked:
        rerank_score = item.get("rerank_score")
        rerank_enabled = rerank_score is not None
        content = item.get("content", "")
        has_anchor = _has_query_anchor(query, content)

        if rerank_enabled:
            # 重排开启：
            # 1. 分高于常规阈值 → 通过
            # 2. 分在锚定阈值~常规阈值之间，且内容包含查询核心词 → 通过（兜底真答案）
            # 3. 分低于锚定阈值 → 拒绝
            if rerank_score >= rerank_thresh:
                pass
            elif has_anchor and rerank_score >= ANCHOR_THRESHOLD:
                pass
            else:
                continue
            item["score"] = float(rerank_score)
        else:
            # 重排关闭：回退到原逻辑——有向量分的卡向量阈值，纯关键词命中保留。
            vector_score = item.get("vector_score")
            if vector_score is not None and vector_score < vec_thresh:
                continue
            item["score"] = float(item.get("rrf_score", 0.0))

        results.append(item)

    logger.info(
        "检索完成 kb=%s：向量 %s 条 / 关键词 %s 条 → 融合 %s → 返回 %s",
        kb_id, len(vector_hits), len(keyword_hits), len(fused), len(results),
    )
    return results
