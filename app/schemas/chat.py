#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""问答与会话相关出入参。"""
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class ChatRequest(BaseModel):
    kb_id: int
    question: str = Field(..., min_length=1, max_length=2000)
    conversation_id: Optional[int] = None
    stream: bool = True


class SourceItem(BaseModel):
    doc_id: int
    doc_title: str = ""
    chunk_id: int
    page_no: int = 0
    score: float = 0.0
    snippet: str = ""
    ref_index: int = 0   # 正文 [n] 的编号，前端据此对齐角标与卡片


class ChatResponse(BaseModel):
    conversation_id: int
    title: str = "新对话"
    answer: str
    sources: List[SourceItem] = []
    refused: bool = False   # 是否触发拒答


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    sources: Optional[list] = None
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}

    @field_validator("role", mode="before")
    @classmethod
    def _role_to_str(cls, v):
        """role 列是 ENUM，ORM 读回来是枚举成员；这里取 value（小写）给前端，
        与前端 msg.role === 'user' 的判断严格对齐。"""
        return v.value if hasattr(v, "value") else str(v)


class ConversationOut(BaseModel):
    id: int
    kb_id: int
    title: str = "新对话"
    msg_count: int = 0
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}
