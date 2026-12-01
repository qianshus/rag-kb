#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""documents 表：上传的原始文档。

文档处理状态流转：pending → parsing → embedding → indexed / failed
"""
from sqlalchemy import CHAR, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, BigInt, IntUnsigned, TimestampMixin


class Document(Base, TimestampMixin):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(BigInt, primary_key=True, autoincrement=True)
    kb_id: Mapped[int] = mapped_column(
        BigInt,
        ForeignKey("knowledge_bases.id", ondelete="CASCADE", onupdate="CASCADE"),
        nullable=False,
        index=True,
        comment="所属知识库ID",
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    file_size: Mapped[int] = mapped_column(BigInt, nullable=False, default=0)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    file_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False, default="")  # SHA-256，秒传去重
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    error_msg: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    chunk_count: Mapped[int] = mapped_column(IntUnsigned, nullable=False, default=0)
