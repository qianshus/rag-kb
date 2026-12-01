#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OpenAI 兼容协议实现：DeepSeek / 内网 API / 其他兼容服务。

只改 .env 里的 OPENAI_BASE_URL 和 OPENAI_MODEL 即可切换厂商。
"""
import json
from typing import Iterator, List

import requests

from app.services.llm.base import BaseLLMModule


class OpenAICompatLLM(BaseLLMModule):
    def __init__(self):
        from app.core.config import settings
        self.base_url = str(settings.OPENAI_BASE_URL).rstrip("/")
        self.model = str(settings.OPENAI_MODEL)
        self.api_key = str(settings.OPENAI_API_KEY or "")
        self.timeout = float(getattr(settings, "LLM_TIMEOUT", getattr(settings, "AI_REQUEST_TIMEOUT", 60)))

    def _build_headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

    def chat(
        self,
        messages: List[dict],
        temperature: float = 0.3,
        max_tokens: int = 1024,
        **kwargs,
    ) -> str:
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        payload.update({k: v for k, v in kwargs.items() if k not in ("stream",)})
        resp = requests.post(url, headers=self._build_headers(), json=payload, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]

    def stream_chat(
        self,
        messages: List[dict],
        temperature: float = 0.3,
        max_tokens: int = 1024,
        **kwargs,
    ) -> Iterator[str]:
        """POST {base_url}/chat/completions，逐行解析 data: 前缀。

        红线：api_key 只走请求头，绝不写入日志。
        """
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        payload.update({k: v for k, v in kwargs.items() if k not in ("stream",)})
        with requests.post(url, headers=self._build_headers(), json=payload, stream=True, timeout=self.timeout) as resp:
            resp.raise_for_status()
            buffer = ""
            for raw_chunk in resp.iter_content(chunk_size=None, decode_unicode=True):
                if not raw_chunk:
                    continue
                buffer += raw_chunk
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    line = line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[len("data:"):].strip()
                    if data_str == "[DONE]":
                        return
                    try:
                        data = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    choices = data.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    piece = delta.get("content")
                    if piece:
                        yield piece
