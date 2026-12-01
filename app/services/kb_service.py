#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""知识库业务逻辑：增删改查。

删除知识库是最容易出事的操作：必须先清向量，再删库记录。
顺序反了（先删行、后清向量）会留下永远查不到、却仍在被检索命中的悬空向量。
"""
import logging

from sqlalchemy import select

from app.core.exceptions import NotFoundError, ValidationError
from app.core.faiss_store import get_store
from app.models.chunk import Chunk
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase

logger = logging.getLogger(__name__)


def get_kb(db, user_id: int, kb_id: int) -> KnowledgeBase:
    """取知识库并校验归属，越权一律按"不存在"处理，不泄露他人库的存在性。"""
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None or kb.user_id != user_id:
        raise NotFoundError(f"知识库 {kb_id} 不存在")
    return kb


def get_by_name(db, user_id: int, name: str) -> KnowledgeBase:
    """按名字取当前用户名下的知识库，演示脚本与登录后默认进入使用。"""
    return db.scalar(
        select(KnowledgeBase)
        .where(KnowledgeBase.user_id == user_id, KnowledgeBase.name == name)
        .order_by(KnowledgeBase.id.desc())
    )


def create_kb(db, user_id: int, payload) -> KnowledgeBase:
    kb = KnowledgeBase(
        user_id=user_id,
        name=payload.name,
        description=getattr(payload, "description", "") or "",
        chunk_size=getattr(payload, "chunk_size", None) or 512,
        chunk_overlap=getattr(payload, "chunk_overlap", None) or 64,
        top_k=getattr(payload, "top_k", None) or 5,
    )
    db.add(kb)
    db.commit()
    db.refresh(kb)
    return kb


def list_kb(db, user_id: int):
    return db.scalars(
        select(KnowledgeBase).where(KnowledgeBase.user_id == user_id).order_by(KnowledgeBase.id.desc())
    ).all()


def update_kb(db, user_id: int, kb_id: int, payload) -> KnowledgeBase:
    kb = get_kb(db, user_id, kb_id)
    if getattr(payload, "name", None) is not None:
        kb.name = payload.name
    if getattr(payload, "description", None) is not None:
        kb.description = payload.description
    # 分块参数改动不影响已入库的分块；要生效需重新入库文档
    for field in ("chunk_size", "chunk_overlap", "top_k", "score_threshold"):
        value = getattr(payload, field, None)
        if value is not None:
            setattr(kb, field, value)
    db.commit()
    db.refresh(kb)
    return kb


def delete_kb(db, user_id: int, kb_id: int) -> dict:
    """删除知识库：先清向量，再级联删文档与分块。"""
    kb = get_kb(db, user_id, kb_id)

    faiss_ids = list(db.scalars(select(Chunk.faiss_id).where(Chunk.kb_id == kb.id)).all())
    removed = get_store().remove(faiss_ids) if faiss_ids else 0

    db.delete(kb)
    db.commit()
    logger.info("删除知识库 %s，清理向量 %s 条", kb_id, removed)
    return {"kb_id": kb_id, "removed_vectors": removed}


def assert_ext_not_empty(value: str, field: str) -> None:
    if not (value or "").strip():
        raise ValidationError(f"{field} 不能为空")
