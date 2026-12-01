#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跑评测集，输出四项指标报告。

用法：python eval/run_eval.py <kb_id>
"""
import json
import sys
from pathlib import Path

TESTSET = Path(__file__).parent / "testset.jsonl"


def load_testset() -> list:
    items = []
    with open(TESTSET, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def run(kb_id: int) -> dict:
    """对每条问题跑一次问答，收集引用与拒答情况。

    建议按 type 分组统计：faq / principle / refusal / 越权 / 幻觉诱导，
    分母太小的指标（如 300 条算 95% 正确率）统计上不可靠，评测集应 ≥ 1000 条。
    """
    raise NotImplementedError


def report(metrics: dict) -> None:
    """打印指标表：召回率 / 忠实度 / 引用正确率 / 拒答正确率。"""
    raise NotImplementedError


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("用法：python eval/run_eval.py <kb_id>")
    report(run(int(sys.argv[1])))
