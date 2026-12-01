#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mock LLM：离线演示 / 无 API Key 时的兜底实现。

与历史上那版只返回固定套话的 Mock 不同，这里直接从提示词里的
参考资料块抽出原文要点逐条返回，因此离线模式下也能给出**文档里的具体内容**，
不会出现"有明确说明""可参考资料"这类空话。

接口遵统一契约（见 base.py）：
    chat(messages)        -> str
    stream_chat(messages) -> Iterator[str]
"""
import re
from typing import Iterator, List

from app.services.llm.base import BaseLLMModule
from app.services.llm.prompt import REFUSAL_MESSAGE

# 匹配 build_messages() 拼出的每个资料块：
#   [1] 来自《mysql_index.md》（第一章）：
#   <正文>
# 直到下一个 [n] 来自《 或 结尾说明前为止。
_REF_BLOCK_RE = re.compile(
    r"\[(\d+)\]\s*来自《(.+?)》(?:（.*?）)?：\s*\n(.*?)(?=\n\[\d+\]\s*来自《|\n\n请严格|\Z)",
    re.DOTALL,
)

# 单条要点最多回吐的字符数，防止一段超长内容把界面刷屏
_MAX_ITEM_CHARS = 400


class MockLLM(BaseLLMModule):
    """模拟大模型，直接从参考资料提取内容返回。"""

    # ------------------------------------------------------------ 内部
    def _extract_refs(self, messages: List[dict]) -> List[tuple]:
        """从最后一条 user 消息里解析出 [(编号, 文档名, 正文), ...]。"""
        user_msg = next(
            (m for m in reversed(messages) if m.get("role") == "user"), None
        )
        if not user_msg:
            return []
        content = user_msg.get("content") or ""
        if "参考资料：" not in content:
            return []
        part = content.split("参考资料：", 1)[1]
        refs = []
        for n, name, body in _REF_BLOCK_RE.findall(part):
            refs.append((int(n), name.strip(), body.strip()))
        return refs

    def _compose(self, messages: List[dict]) -> str:
        """把召回片段整理成带 [n] 引用的回答；无可参考资料则拒答。"""
        refs = self._extract_refs(messages)
        if not refs:
            return REFUSAL_MESSAGE

        lines: List[str] = ["根据参考资料，与问题相关的内容如下：", ""]
        for n, _name, body in refs:
            clean = re.sub(r"\s+", " ", body).strip()
            if len(clean) < 8:
                continue
            if len(clean) > _MAX_ITEM_CHARS:
                clean = clean[:_MAX_ITEM_CHARS] + "…"
            lines.append(f"- {clean} [{n}]")

        if len(lines) <= 2:
            return REFUSAL_MESSAGE
        return "\n".join(lines)

    # ------------------------------------------------------------ 契约实现
    def chat(
        self,
        messages: List[dict],
        temperature: float = 0.3,
        max_tokens: int = 1024,
        **kwargs,
    ) -> str:
        return self._compose(messages)

    def stream_chat(
        self,
        messages: List[dict],
        temperature: float = 0.3,
        max_tokens: int = 1024,
        **kwargs,
    ) -> Iterator[str]:
        text = self._compose(messages)
        step = 12
        for i in range(0, len(text), step):
            yield text[i:i + step]


__all__ = ["MockLLM"]
