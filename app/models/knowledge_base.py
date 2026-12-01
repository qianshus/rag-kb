#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""knowledge_bases 表：知识库及分块参数。

分块参数放在库级别，方便做 A/B 对比实验：同一批文档在两个库里
分别用 256 / 512 / 1024 token 切，跑召回率对比，用数据选参数。
"""
from typing import Optional

from sqlalchemy import ForeignKey, Numeric, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, BigInt, IntUnsigned, TimestampMixin, TinyInt


class KnowledgeBase(Base, TimestampMixin):
    __tablename__ = "knowledge_bases"

    id: Mapped[int] = mapped_column(BigInt, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInt,
        ForeignKey("users.id", ondelete="CASCADE", onupdate="CASCADE"),
        nullable=False,
        comment="所属用户ID",
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    embedding_model: Mapped[str] = mapped_column(String(80), nullable=False, default="bge-m3")
    embedding_dim: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1024)

    # 分块参数（单位 token，与 app.utils.text.count_tokens 同一口径）
    chunk_size: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=512)
    chunk_overlap: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=64)

    # 检索参数
    top_k: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=5)
    score_threshold: Mapped[float] = mapped_column(Numeric(4, 3), nullable=False, default=0.500)

    doc_count: Mapped[int] = mapped_column(IntUnsigned, nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(IntUnsigned, nullable=False, default=0)
    status: Mapped[int] = mapped_column(TinyInt, nullable=False, default=1)
