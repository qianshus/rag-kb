#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文档相关出入参。"""
from typing import Optional

from pydantic import BaseModel


class DocOut(BaseModel):
    id: int
    kb_id: int
    filename: str
    file_type: str = ""
    file_size: int = 0
    status: str = "pending"
    chunk_count: int = 0
    error_msg: str = ""

    model_config = {"from_attributes": True}


class UploadResult(BaseModel):
    doc_id: int
    status: str
    duplicated: bool = False   # 命中秒传
    message: str = ""
