#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""知识库接口：增删改查。"""
from fastapi import APIRouter

from app.api.deps import CurrentUser, DBSession
from app.schemas.kb import KBCreate, KBOut, KBUpdate
from app.services import kb_service

router = APIRouter(prefix="/api/kb", tags=["知识库"])


@router.post("", response_model=KBOut, summary="新建知识库")
def create_kb(payload: KBCreate, user: CurrentUser, db: DBSession):
    return kb_service.create_kb(db, user.id, payload)


@router.get("", response_model=list[KBOut], summary="知识库列表")
def list_kb(user: CurrentUser, db: DBSession):
    return kb_service.list_kb(db, user.id)


@router.put("/{kb_id}", response_model=KBOut, summary="改名字/描述/分块参数")
def update_kb(kb_id: int, payload: KBUpdate, user: CurrentUser, db: DBSession):
    return kb_service.update_kb(db, user.id, kb_id, payload)


@router.delete("/{kb_id}", summary="删除知识库（连带文档、分块与向量）")
def delete_kb(kb_id: int, user: CurrentUser, db: DBSession):
    return kb_service.delete_kb(db, user.id, kb_id)
