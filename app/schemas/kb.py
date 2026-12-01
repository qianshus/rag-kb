#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""知识库相关出入参。"""
from typing import Optional

from pydantic import BaseModel, Field


class KBCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field("", max_length=500)
    # TODO: 分块与检索参数，带默认值与范围校验
    chunk_size: int = Field(512, ge=128, le=2048)
    chunk_overlap: int = Field(64, ge=0, le=512)


class KBUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    description: Optional[str] = Field(None, max_length=500)


class KBOut(KBCreate):
    id: int
    doc_count: int = 0
    chunk_count: int = 0

    model_config = {"from_attributes": True}
