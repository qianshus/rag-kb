#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重排编排：调 core 的重排模型对融合结果精排。

注意与 app/core/reranker.py 的分工：那边是模型单例（只管加载与推理，返回 sigmoid 概率分），
这边是编排逻辑（管输入输出字段、与检索链路的衔接）。

重排关闭时，core 返回 [(idx, None)]，这里把 rerank_score 设为 None，让下游编排层能识别，
而不是把 None 当成"分数为 0"。
"""
from typing import List


def rerank(query: str, candidates: List[dict], top_n: int) -> List[dict]:
    """交叉编码精排，返回 Top-N，每项写入 rerank_score（0~1 的相关性概率，None=未重排）。

    关掉重排（RERANK_ENABLED=false）时，core 会退化成「按原序取前 top_n」、
    分数置 None——这样"有/无重排"的对比实验只改一个环境变量，检索链路
    其余部分完全不用动，实验结论也更可信。
    """
    if not candidates:
        return []

    from app.core.reranker import get_reranker

    pairs = get_reranker().rerank(query, [c["content"] for c in candidates], top_n)

    results = []
    for idx, prob in pairs:
        item = dict(candidates[idx])
        item["rerank_score"] = None if prob is None else float(prob)
        results.append(item)
    return results
