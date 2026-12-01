#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分块：按知识库配置的参数切分。

作品集的核心实验点：同一批文档用 256 / 512 / 1024 token 三档分别跑，
用召回率对比选出最终参数。

切分策略：段落 → 句子 → 逗号 逐级降级，单块始终不超过 chunk_size；
同一页同一章节内的相邻小块会再合并一次，避免标题行这类单行块
把语义稀释掉。
"""
from dataclasses import dataclass, field
from typing import Dict, List

from app.utils.text import count_tokens

# 由粗到细的分隔符：先按段落切，切不动再按句子，最后按逗号
_SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", "! ", "? ", ". ", "; ", "，", ", ", " "]


@dataclass
class Chunk:
    """一个分块及其元数据。"""
    content: str
    chunk_index: int = 0
    section_path: str = ""
    page_no: int = 0
    token_count: int = field(default=0)

    def __post_init__(self) -> None:
        if not self.token_count:
            self.token_count = count_tokens(self.content)


def _hard_split(text: str, chunk_size: int) -> List[str]:
    """最后手段：没有任何有效分隔符时按比例硬切。

    按"字符数/token 数"的实测比例换算窗口宽度，比拍脑袋定字数准确。
    """
    total = count_tokens(text)
    if total <= chunk_size:
        return [text] if text.strip() else []
    width = max(1, int(len(text) * chunk_size / total))
    return [text[i:i + width] for i in range(0, len(text), width) if text[i:i + width].strip()]


def _split_recursive(text: str, chunk_size: int, seps: List[str] = None) -> List[str]:
    """递归切分：在不超过 chunk_size 的前提下尽量保持语义完整。"""
    text = (text or "").strip()
    if not text:
        return []
    if count_tokens(text) <= chunk_size:
        return [text]

    seps = _SEPARATORS if seps is None else seps
    for index, sep in enumerate(seps):
        parts = text.split(sep)
        if len(parts) <= 1:
            continue
        # 把分隔符拼回去，保证各片拼接后与原文本一致（不丢标点、不丢换行）
        rebuilt = [p + sep for p in parts[:-1]] + [parts[-1]]
        rebuilt = [p for p in rebuilt if p.strip()]

        # 贪心合并邻近片段，凑到接近 chunk_size 再落一块
        merged, buffer = [], ""
        for piece in rebuilt:
            candidate = f"{buffer}{piece}" if buffer else piece
            if buffer and count_tokens(candidate) > chunk_size:
                merged.append(buffer)
                buffer = piece
            else:
                buffer = candidate
        if buffer:
            merged.append(buffer)

        # 仍然超限的片继续用更细的分隔符递归
        result = []
        for piece in merged:
            if count_tokens(piece) > chunk_size:
                result.extend(_split_recursive(piece, chunk_size, seps[index + 1:]))
            else:
                result.append(piece)
        return result

    return _hard_split(text, chunk_size)


def _tail_tokens(text: str, n: int) -> str:
    """取末尾 n 个 token 对应的文本片段。

    用二分定位字符位置，tokenizer 与估算两种口径都能给出正确结果。
    """
    if n <= 0 or not text:
        return ""
    if count_tokens(text) <= n:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi) // 2
        if count_tokens(text[mid:]) <= n:
            hi = mid
        else:
            lo = mid + 1
    return text[lo:]


def _apply_overlap(pieces: List[str], chunk_overlap: int) -> List[str]:
    """给相邻块加上重叠，避免强制切断处丢失上下文。"""
    if chunk_overlap <= 0 or len(pieces) <= 1:
        return pieces
    out = [pieces[0]]
    for prev, cur in zip(pieces, pieces[1:]):
        tail = _tail_tokens(prev, chunk_overlap)
        out.append(f"{tail}{cur}" if tail else cur)
    return out


def _merge_adjacent(chunks: List[Chunk], chunk_size: int) -> List[Chunk]:
    """合并相邻小块：
    1. 同一位置(page_no, section_path)下相邻不超限直接合并
    2. 长度<50字的短标题块，自动和下一个内容块合并（跨section_path也合并），
       避免"项目经验""教育背景"这类光杆标题单独成块，和内容分离导致检索失败
    """
    if not chunks:
        return []
    out = [chunks[0]]
    for cur in chunks[1:]:
        last = out[-1]
        same_place = cur.page_no == last.page_no and cur.section_path == last.section_path
        joined = f"{last.content}\n{cur.content}"
        # 情况1：同一位置，合并不超限 → 合并
        if same_place and count_tokens(joined) <= chunk_size:
            last.content = joined
            last.token_count = count_tokens(joined)
            # 短标题合并后，section_path用内容的section_path
            if last.section_path != cur.section_path:
                last.section_path = cur.section_path
        # 情况2：上一块是短标题（长度<50字，无标点结尾，符合标题特征）→ 强制合并到下一块
        elif (last.token_count < 20 and len(last.content.strip()) < 50 
              and not last.content.strip().endswith(("。", "，", "；", "：", ":", "！", "？", ".", ","))):
            last.content = joined
            last.token_count = count_tokens(joined)
            last.section_path = cur.section_path
            last.page_no = cur.page_no
        else:
            out.append(cur)
    return out


def split(text: str, chunk_size: int = 512, chunk_overlap: int = 64) -> List[Chunk]:
    """纯文本定长滑动窗口分块，单位是 token 而非字符。"""
    content = (text or "").strip()
    if not content:
        return []
    pieces = _split_recursive(content, chunk_size)
    pieces = _apply_overlap(pieces, chunk_overlap)
    return [
        Chunk(content=piece, chunk_index=i, token_count=count_tokens(piece))
        for i, piece in enumerate(pieces)
    ]


def split_blocks(blocks: List[Dict], chunk_size: int = 512, chunk_overlap: int = 64) -> List[Chunk]:
    """入库链路实际调用的入口：按块切分，保留页码与章节，再合并相邻小块。

    页码与章节直接取自解析结果，不依赖字符偏移量——清洗改过长度也不会错位。
    """
    raw: List[Chunk] = []
    for block in blocks or []:
        page_no = int(block.get("page_no") or 0)
        section_path = str(block.get("section_path") or "")[:500]
        for chunk in split(str(block.get("text") or ""), chunk_size, chunk_overlap):
            raw.append(
                Chunk(
                    content=chunk.content,
                    section_path=section_path,
                    page_no=page_no,
                    token_count=chunk.token_count,
                )
            )
    merged = _merge_adjacent(raw, chunk_size)
    for index, chunk in enumerate(merged):
        chunk.chunk_index = index
    return merged


def split_by_structure(text: str, chunk_size: int = 1024) -> List[Chunk]:
    """按标题层级结构化切分：同一章节内容不拆散，适合规程类文档。

    章节长度超过 chunk_size 时才降级到窗口切分。
    """
    import re

    lines = (text or "").split("\n")
    sections: List[Dict] = []
    stack: List[str] = []
    buffer: List[str] = []
    current_path = ""

    def flush() -> None:
        if buffer and any(line.strip() for line in buffer):
            sections.append({"section_path": current_path, "text": "\n".join(buffer).strip()})

    for line in lines:
        matched = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
        if matched:
            flush()
            buffer = []
            level = len(matched.group(1))
            title = matched.group(2).strip()
            stack = stack[: level - 1]
            stack.append(title)
            current_path = " > ".join(stack)
            buffer.append(line.strip())
        else:
            buffer.append(line)
    flush()

    chunks: List[Chunk] = []
    for section in sections:
        for piece in _split_recursive(section["text"], chunk_size):
            chunks.append(Chunk(content=piece, section_path=section["section_path"]))
    for index, chunk in enumerate(chunks):
        chunk.chunk_index = index
    return chunks
