#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""结果融合：RRF（Reciprocal Rank Fusion）。

两路召回的分数口径不同（内积相似度 vs BM25 相关度），数值范围完全不重叠，
直接相加等于让量纲大的那一路独占话语权。按名次倒数求和只用到"排第几"，
天然避开量纲问题，也不用给两路调权重。
"""
from typing import List


def rrf_fuse(result_lists: List[List[dict]], k: int = 60) -> List[dict]:
    """多路召回结果按 RRF 融合，返回按融合分降序的列表。

    公式：score(d) = Σ 1 / (k + rank_i(d))

    k 取 60 是原论文的经验值：它把相邻名次之间的差距压平，避免某一路的
    第 1 名因为排得靠前就压过另一路的一致命中。

    以 chunk_id 判定"是不是同一条分块"——只有两路都命中的分块才算拿到
    多处证据，融合分自然更高，这也正是混合检索想要的效果。
    """
    fused: dict = {}
    for results in result_lists:
        if not results:
            continue
        source = results[0].get("source", "unknown")
        for rank, item in enumerate(results, start=1):
            key = item.get("chunk_id")
            if key is None:
                continue
            entry = fused.get(key)
            if entry is None:
                entry = dict(item)
                entry["rrf_score"] = 0.0
                entry["matched_by"] = []
                fused[key] = entry
            entry["rrf_score"] += 1.0 / (k + rank)
            if source not in entry["matched_by"]:
                entry["matched_by"].append(source)
            # 保留各路原始分：只用于调参与对比实验查看，不参与排序
            entry[f"{source}_score"] = float(item.get("score", 0.0))

    return sorted(fused.values(), key=lambda x: x["rrf_score"], reverse=True)
