#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""评测接口：触发评测、查看最近报告。"""
from fastapi import APIRouter

from app.api.deps import CurrentUser, DBSession
from app.services import eval_service, kb_service

router = APIRouter(prefix="/api/eval", tags=["评测"])


@router.post("/run", summary="跑评测集并返回指标")
def run_eval(kb_id: int, user: CurrentUser, db: DBSession):
    """同步执行：检索要加载模型，第一次跑会比较慢，请耐心等待。"""
    kb_service.get_kb(db, user.id, kb_id)
    return eval_service.run_eval(db, kb_id)


@router.get("/report", summary="查看最近一次评测报告")
def get_report(kb_id: int, user: CurrentUser, db: DBSession):
    kb_service.get_kb(db, user.id, kb_id)
    return eval_service.last_report(kb_id)
