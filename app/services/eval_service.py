#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""评测业务：跑评测集，算召回率、引用率、拒答正确率。

评测集格式（JSONL，一行一条）：
    {"question": "MySQL 索引怎么优化", "source": "mysql_index.md", "type": "faq"}
    {"question": "今天天气怎么样",       "type": "refusal"}

字段说明：
  question —— 必填，用户问句
  source   —— 选填，该问题的标准答案所在文件名；用于算命中率（Recall@k）
  type     —— 选填，faq / principle 为普通题；refusal 为「本应拒答」的题

指标口径（如实说明局限，不虚报）：
  recall@k       —— 有 source 的题里，Top-k 召回结果包含该 source 的比例
  refusal_acc    —— refusal 题里，检索为空（即会触发拒答）的比例
  citation_rate  —— 非 refusal 题里，有引用返回的比例（引用正确率的近似）
  faithfulness   —— 需要 LLM 逐条判「回答是否全来自资料」，本模块不自动算，
                    留空并标注，避免用假指标充数

作品集场景下这套指标够讲清「我怎么量化检索质量」；若正文要写 95% 这种数字，
评测集规模需 ≥1000 条并单独建拒答集 / 越权集 / 幻觉诱导集各 100 条，
否则分母太小、置信区间宽得没有意义。
"""
import json
import logging
from pathlib import Path
from typing import Dict, List, Optional

from app.core.config import BASE_DIR
from app.services.retrieval import retrieve

logger = logging.getLogger(__name__)

DEFAULT_TESTSET = BASE_DIR / "eval" / "testset.jsonl"
REPORT_DIR = BASE_DIR / "data" / "eval_reports"
TOP_K = 5


def _load_testset(path: Optional[str]) -> List[dict]:
    """读评测集；文件不存在或为空返回空列表（上层据此给"还没建评测集"的提示）。"""
    p = Path(path) if path else DEFAULT_TESTSET
    if not p.exists():
        return []
    items = []
    with open(p, encoding="utf-8") as fp:
        for line in fp:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                logger.warning("评测集存在无法解析的行，已跳过：%s", line[:60])
    return items


def _report_path(kb_id: int) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    return REPORT_DIR / f"kb_{kb_id}.json"


def compute_metrics(predictions: List[dict], goldens: List[dict]) -> dict:
    """按题类分别统计，返回指标字典。"""
    recall_hit = recall_total = 0
    refusal_hit = refusal_total = 0
    citation_hit = citation_total = 0
    details = []

    for gold, pred in zip(goldens, predictions):
        gtype = (gold.get("type") or "faq").lower()
        hits = pred.get("hits") or []
        sources = {h.get("filename") for h in hits}
        cited = bool(pred.get("cited"))

        if gtype == "refusal":
            refusal_total += 1
            ok = len(hits) == 0
            refusal_hit += int(ok)
            details.append({"question": gold.get("question"), "type": gtype,
                            "ok": ok, "hits": len(hits)})
            continue

        if gold.get("source"):
            recall_total += 1
            ok = gold["source"] in sources
            recall_hit += int(ok)
            details.append({"question": gold.get("question"), "type": gtype,
                            "ok": ok, "hit_sources": sorted(s for s in sources if s)})

        citation_total += 1
        citation_hit += int(cited)

    def ratio(a: int, b: int) -> Optional[float]:
        return round(a / b, 4) if b else None

    return {
        "total": len(goldens),
        "recall_at_k": ratio(recall_hit, recall_total),
        "recall_total": recall_total,
        "refusal_acc": ratio(refusal_hit, refusal_total),
        "refusal_total": refusal_total,
        "citation_rate": ratio(citation_hit, citation_total),
        "citation_total": citation_total,
        "faithfulness": None,               # 需 LLM 逐条判，本模块不臆造
        "top_k": TOP_K,
        "details": details,
    }


def run_eval(db, kb_id: int, testset_path: Optional[str] = None) -> Dict:
    """跑一遍评测集。检索走真实链路（含向量召回与重排），每条独立 try，互不拖累。"""
    items = _load_testset(testset_path)
    if not items:
        return {
            "kb_id": kb_id,
            "total": 0,
            "message": (
                "未找到评测集。请在 eval/testset.jsonl 按 "
                '{"question":"...","source":"xxx.md","type":"faq"} 每行一条写入后重跑。'
            ),
        }

    predictions = []
    for item in items:
        question = (item.get("question") or "").strip()
        try:
            hits = retrieve(kb_id=kb_id, query=question, top_k=TOP_K) if question else []
            predictions.append({"hits": hits, "cited": bool(hits)})
        except Exception as exc:                     # noqa: BLE001
            logger.exception("评测单条失败：%s", question)
            predictions.append({"hits": [], "cited": False, "error": str(exc)})

    metrics = compute_metrics(predictions, items)
    metrics["kb_id"] = kb_id
    _report_path(kb_id).write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return metrics


def last_report(kb_id: int) -> dict:
    """读最近一次评测报告；没跑过就返回空结构，不报错。"""
    p = _report_path(kb_id)
    if not p.exists():
        return {"kb_id": kb_id, "total": 0, "message": "该知识库还没有跑过评测"}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"kb_id": kb_id, "total": 0, "message": "评测报告已损坏，请重新跑一次"}
