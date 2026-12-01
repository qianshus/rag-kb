#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文本处理工具：token 计数、截断、URL 剥离。

token 口径统一收在这里：分块的 chunk_size / chunk_overlap、chunks.token_count
以及后续的上下文预算都以 count_tokens 为准。混用"字符数"和"token 数"两套口径，
会让同一批文档在不同机器上切出几倍差别的块，召回质量再也无法对齐。
"""
import re
from typing import Optional

from app.core.config import settings

# 只匹配 URL 合法字符，遇到中文标点自然停止，避免把"，（）"一并吞掉
_URL_RE = re.compile(
    r"(?:https?://|www\.)[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+",
    re.IGNORECASE,
)
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]+")

_tokenizer = None
_tokenizer_unavailable = False


def _get_tokenizer():
    """取嵌入模型的 tokenizer；拿不到就返回 None，由估算兜底。

    分块只需要一个"稳定且接近真实"的计数口径，不值得因为模型没下载好
    就把整条入库链路卡死。因此这里允许优雅降级。
    """
    global _tokenizer, _tokenizer_unavailable
    if _tokenizer is not None or _tokenizer_unavailable:
        return _tokenizer
    try:
        from transformers import AutoTokenizer

        _tokenizer = AutoTokenizer.from_pretrained(settings.EMBED_MODEL_PATH)
    except Exception:
        # 模型未下载 / 未装 transformers，退回估算
        _tokenizer_unavailable = True
        _tokenizer = None
    return _tokenizer


def _estimate_tokens(text: str) -> int:
    """无 tokenizer 时的估算口径：中日韩字符 1 字≈1 token，
    拉丁单词 1 词≈1.3 token，数字与标点折算 0.5 token。"""
    cjk = len(_CJK_RE.findall(text))
    words = _LATIN_WORD_RE.findall(text)
    latin_chars = sum(len(w) for w in words)
    rest = max(len(text) - cjk - latin_chars, 0)
    return int(cjk + len(words) * 1.3 + rest * 0.5) + 1


def count_tokens(text: str) -> int:
    """按嵌入模型的 tokenizer 计数；模型不可用时按中英混合规则估算。"""
    if not text:
        return 0
    tokenizer = _get_tokenizer()
    if tokenizer is None:
        return _estimate_tokens(text)
    return len(tokenizer.encode(text, add_special_tokens=False))


def truncate(text: str, max_tokens: int) -> str:
    """按 token 上限截断，保证结果不超过 max_tokens。

    用二分找字符长度而不是按比例估算：tokenizer 与估算口径都能得到保证。
    """
    if not text or max_tokens <= 0:
        return ""
    if count_tokens(text) <= max_tokens:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if count_tokens(text[:mid]) <= max_tokens:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo]


def strip_urls(text: str) -> str:
    """去掉外网 URL：入库时防钓鱼链接，也减少注入载荷的传播面。"""
    if not text:
        return ""
    return _URL_RE.sub(" ", text)
