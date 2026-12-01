#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文本清洗：去页眉页脚、去连续空行、统一空白、去重、字间距归一化。

红线：清洗不得改变正文语义，只做噪声去除。
特别注意——不要压缩行首缩进，Markdown 代码块的缩进和层级靠它撑着，
压平之后代码块就彻底看不出结构了。
"""
import re
from typing import Dict, List
from app.services.ingest.text_normalize import normalize_text

_ZERO_WIDTH = "\u200b\u200c\u200d\ufeff\u2060"
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BLANK_RUN_RE = re.compile(r"\n{3,}")

# 页眉页脚判定：出现在 60% 以上页面、且长度不超过 50 的行
_BOILERPLATE_RATIO = 0.6
_BOILERPLATE_MAX_LEN = 50


def clean(text: str) -> str:
    """单段文本清洗：统一换行与空白、剔除不可见字符、压掉多余空行。"""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    text = "".join(ch for ch in text if ch not in _ZERO_WIDTH)
    text = _CONTROL_RE.sub("", text)
    # 只去行尾空白，保留行首缩进（代码块依赖它）
    lines = [line.rstrip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = _BLANK_RUN_RE.sub("\n\n", text)
    return text.strip()


def dedup_pages(pages: List[str]) -> List[str]:
    """去掉重复页（扫描件常见整页重复），保留首次出现的顺序。"""
    seen, kept = set(), []
    for page in pages:
        key = re.sub(r"\s+", "", page or "")
        if not key:
            continue
        if key in seen:
            continue
        seen.add(key)
        kept.append(page)
    return kept


def strip_boilerplate(pages: List[str]) -> List[str]:
    """识别并移除每页重复出现的页眉页脚。

    返回等长列表（只删行、不删页），便于调用方与其它按页数据保持对齐。
    """
    if len(pages) < 3:
        return list(pages)

    head_count: Dict[str, int] = {}
    tail_count: Dict[str, int] = {}
    for page in pages:
        lines = [ln.strip() for ln in (page or "").split("\n")]
        lines = [ln for ln in lines if ln]
        if not lines:
            continue
        head, tail = lines[0], lines[-1]
        if len(head) <= _BOILERPLATE_MAX_LEN:
            head_count[head] = head_count.get(head, 0) + 1
        if len(tail) <= _BOILERPLATE_MAX_LEN:
            tail_count[tail] = tail_count.get(tail, 0) + 1

    threshold = max(3, int(len(pages) * _BOILERPLATE_RATIO))
    boiler = {line for line, n in head_count.items() if n >= threshold}
    boiler |= {line for line, n in tail_count.items() if n >= threshold}
    if not boiler:
        return list(pages)

    cleaned = []
    for page in pages:
        lines = (page or "").split("\n")
        kept = []
        for idx, line in enumerate(lines):
            stripped = line.strip()
            is_edge = idx == 0 or idx == len(lines) - 1
            if is_edge and stripped in boiler:
                continue
            kept.append(line)
        cleaned.append("\n".join(kept))
    return cleaned


def clean_blocks(blocks: List[Dict]) -> List[Dict]:
    """对 parser 的 blocks 做整体清洗，是入库链路实际调用的入口。

    仅当 blocks 呈"一页一块"形态（PDF 解析结果，page_no 全为正且互不重复）时
    才做页级去重与页眉页脚去除；其它格式没有页的概念，做了反而会误删正文段落。

    注意：清洗会改变文本长度，所以解析阶段算出的任何偏移量在此之后都失效——
    本实现不依赖偏移量，分块所需的页码与章节直接挂在块上，天然免疫这个问题。
    """
    if not blocks:
        return []

    page_nos = [int(b.get("page_no") or 0) for b in blocks]
    page_level = (
        len(blocks) >= 3
        and all(p > 0 for p in page_nos)
        and len(set(page_nos)) == len(page_nos)
    )

    if page_level:
        texts = [str(b.get("text") or "") for b in blocks]
        texts = strip_boilerplate(texts)          # 等长：只删行不删页
        seen, keep = set(), []
        for i, text in enumerate(texts):
            key = re.sub(r"\s+", "", text)
            if not key or key in seen:            # 整页重复（扫描件）直接丢
                continue
            seen.add(key)
            keep.append(i)
        blocks = [{**blocks[i], "text": texts[i]} for i in keep]

    cleaned = []
    for block in blocks:
        text = clean(str(block.get("text") or ""))
        if not text:
            continue
        # 归一化：去字间距、全角转半角，保证关键词能匹配
        text = normalize_text(text)
        cleaned.append({**block, "text": text})
    return cleaned
