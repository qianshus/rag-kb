#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""大模型统一接口。

全项目只认这一套约定：
    llm.chat(messages)         -> str               一次性返回完整文本
    llm.stream_chat(messages)  -> Iterator[str]     流式返回增量文本片段

任何 provider（openai_compat / qwen_local / mock）都必须继承 BaseLLMModule。

历史遗留说明：早期版本里 mock_llm 曾用另一套约定（BaseLLM + generate() +
LLMResponse 对象），与调用方 qa_service 用的 chat()/字符串返回值不兼容，
会导致 `ImportError: cannot import name 'BaseLLM'`。现已全部统一到本文件，
下面的 BaseLLM / LLMResponse 仅作为兼容别名保留，新代码不要再用。
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Iterator, List


class BaseLLMModule(ABC):
    """所有 provider 实现这个接口，业务层只认它。"""

    @abstractmethod
    def chat(
        self,
        messages: List[dict],
        temperature: float = 0.3,
        max_tokens: int = 1024,
        **kwargs,
    ) -> str:
        """一次性返回完整回复字符串。"""

    @abstractmethod
    def stream_chat(
        self,
        messages: List[dict],
        temperature: float = 0.3,
        max_tokens: int = 1024,
        **kwargs,
    ) -> Iterator[str]:
        """流式返回增量文本片段（SSE 用），逐段 yield 字符串。"""


@dataclass
class LLMResponse:
    """兼容旧代码用的返回体。新代码请直接返回字符串。

    mock_llm 之外的实现不要再返回它，qa_service 只接受字符串。
    """
    content: str = ""
    references: List[dict] = field(default_factory=list)
    refused: bool = False


# 兼容别名：老代码 `from .base import BaseLLM` 不再报 ImportError
BaseLLM = BaseLLMModule

__all__ = ["BaseLLMModule", "BaseLLM", "LLMResponse"]
