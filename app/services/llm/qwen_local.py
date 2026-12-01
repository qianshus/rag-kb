#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地模型实现（Qwen3-4B-Instruct-AWQ 等，8G 显存可跑）。

作品集暂不启用：默认 LLM_PROVIDER=mock，想走本地模型把 .env 里
LLM_PROVIDER=local 打开，并装好 vllm/transformers 的 AWQ 依赖。
"""
from typing import Iterator, List

from app.services.llm.base import BaseLLMModule


class QwenLocalLLM(BaseLLMModule):
    def __init__(self):
        try:
            from app.core.config import settings
            from transformers import AutoModelForCausalLM, AutoTokenizer
            self.model_path = settings.LOCAL_MODEL_PATH
            self.max_tokens = settings.LOCAL_MODEL_MAX_TOKENS
            self.tokenizer = AutoTokenizer.from_pretrained(self.model_path, trust_remote_code=True)
            self.model = AutoModelForCausalLM.from_pretrained(
                self.model_path, device_map="auto", trust_remote_code=True,
            ).eval()
            self._loaded = True
            print(f"[LLM] 本地模型 {self.model_path} 加载完成")
        except Exception as e:
            raise RuntimeError(f"本地模型加载失败：{e}")

    def chat(
        self,
        messages: List[dict],
        temperature: float = 0.3,
        max_tokens: int = 1024,
        **kwargs,
    ) -> str:
        text = self.tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = self.tokenizer(text, return_tensors="pt").to(self.model.device)
        out = self.model.generate(
            **inputs,
            max_new_tokens=max_tokens,
            temperature=temperature,
            do_sample=temperature > 0,
        )
        gen = out[0][inputs.input_ids.shape[1]:]
        return self.tokenizer.decode(gen, skip_special_tokens=True)

    def stream_chat(
        self,
        messages: List[dict],
        temperature: float = 0.3,
        max_tokens: int = 1024,
        **kwargs,
    ) -> Iterator[str]:
        """8G 显存走流式会更省内存。实现留给后续，这里先 fallback 到非流式逐字吐。"""
        full = self.chat(messages, temperature=temperature, max_tokens=max_tokens, **kwargs)
        for ch in full:
            yield ch
