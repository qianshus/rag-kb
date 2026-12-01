#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RAG 提示词模板与引用/拒答工具。

调用方（app/services/qa_service.py）依赖本模块导出的五个名字：
    SYSTEM_PROMPT      —— 系统提示词
    REFUSAL_MESSAGE    —— 统一拒答话术（唯一出处，别处不要另起字符串）
    build_messages()   —— 把问题 + 参考资料 + 历史拼成 OpenAI 格式消息列表
    extract_citations()—— 从模型输出里抽出 [n] 引用，映射回检索结果
    is_refusal()       —— 判断模型输出是否为拒答
"""
import re
from typing import List

# 拒答话术的唯一出处。qa_service 通过 `from ... import REFUSAL_MESSAGE` 再导出。
REFUSAL_MESSAGE = "根据现有资料无法回答该问题。"

SYSTEM_PROMPT = """你是一个专业的知识库问答助手，请严格遵守以下规则：

1. 【核心规则】所有回答必须完全基于提供的参考资料，绝对不允许编造参考资料中没有的内容。
2. 【事实优先】必须提取并列出参考资料中的具体事实、细节、数据、要点，绝对禁止使用"有明确说明""相关内容可参考资料""建议结合资料实践"这类空泛套话。
3. 【禁止复述问题】不要重复用户的问题，也不要复述"根据参考资料"之类的开场白超过一句，直接给出答案。
4. 【引用规范】每一个具体事实后面都要标注来源编号，如 [1]、[2]，编号必须对应参考资料的序号。
5. 【无答案处理】如果参考资料中完全没有与问题相关的内容，必须原样输出："根据现有资料无法回答该问题。"，不要说任何其他内容。
6. 【无关内容过滤】如果问题与参考资料无关（闲聊、天气、实时新闻等超出资料范围的问题），必须原样输出："根据现有资料无法回答该问题。"
7. 【回答结构】按要点分条列出，每条都要有对应引用；语言简洁准确，不要总结套话。
"""


def build_messages(
    query: str,
    contexts: List[dict],
    history: List[dict] | None = None,
) -> List[dict]:
    """构造 RAG 对话消息列表（OpenAI 格式）。

    :param query:    用户当前问题
    :param contexts: 检索结果，每项至少含 content / file_name(或 doc_title) / chunk_id
    :param history:  历史对话 [{"role": "user"/"assistant", "content": str}]
    """
    messages: List[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]

    if history:
        for h in history:
            role = h.get("role")
            content = h.get("content")
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})

    if contexts:
        blocks = []
        for i, ctx in enumerate(contexts, 1):
            name = ctx.get("file_name") or ctx.get("doc_title") or "未命名文档"
            section = ctx.get("section") or ""
            header = f"[{i}] 来自《{name}》"
            if section:
                header += f"（{section}）"
            blocks.append(f"{header}：\n{ctx.get('content', '')}")
        context_text = (
            "参考资料：\n"
            + "\n\n".join(blocks)
            + "\n\n请严格根据以上参考资料回答用户的问题，遵守系统提示词规则。"
        )
        messages.append({"role": "user", "content": f"{context_text}\n\n用户问题：{query}"})
    else:
        messages.append({"role": "user", "content": f"用户问题：{query}"})

    return messages


# 兼容旧调用名
def build_rag_prompt(query: str, contexts: List[dict], history: List[dict] | None = None):
    return build_messages(query, contexts, history=history)


_CITE_RE = re.compile(r"\[(\d{1,2})\]")


def extract_citations(text: str, contexts: List[dict]) -> List[dict]:
    """从模型输出里抽出 [n] 引用，按出现顺序映射回检索结果。

    返回每项含 ref_index(1 基) / chunk_id / file_name / content，
    供 chat_service 用 contexts 补齐 doc_id、page、score 等展示字段。
    只返回合法且不重复的编号；一个都没有则返回空列表（上层据此判定为幻觉）。
    """
    if not text or not contexts:
        return []
    seen = set()
    out: List[dict] = []
    for m in _CITE_RE.finditer(text):
        n = int(m.group(1))
        if n < 1 or n > len(contexts) or n in seen:
            continue
        seen.add(n)
        ctx = contexts[n - 1]
        out.append({
            "ref_index": n,
            "chunk_id": ctx.get("chunk_id"),
            "file_name": ctx.get("file_name") or ctx.get("doc_title") or "",
            "content": ctx.get("content") or "",
        })
    return out


def is_refusal(text: str) -> bool:
    """判断模型输出是否为拒答。

    宽松处理：模型可能给拒答话术加前缀/后缀，只要出现核心句即判定为拒答。
    """
    if not text:
        return True
    t = text.strip()
    if REFUSAL_MESSAGE.rstrip("。") in t:
        return True
    # 极短的、只提到"无法回答/无法确定"类字样的，也视为拒答
    if len(t) <= 60 and ("无法回答" in t or "无法确定" in t or "没有相关" in t):
        return True
    return False


__all__ = [
    "SYSTEM_PROMPT",
    "REFUSAL_MESSAGE",
    "build_messages",
    "build_rag_prompt",
    "extract_citations",
    "is_refusal",
]
