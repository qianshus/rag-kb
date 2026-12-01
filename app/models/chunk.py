#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""chunks 表：分块正文与元数据。

全项目最关键的衔接点：faiss_id 指向 FAISS 索引中的向量位置。

注意：本表按 init_db.sql 只有 created_at，没有 updated_at，
因此不继承 TimestampMixin——继承了会让 SQLAlchemy 在每次查询时
都去 SELECT updated_at，MySQL 直接报 1054 Unknown column。
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, SmallInteger, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, BigInt, IntUnsigned, TinyInt


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(BigInt, primary_key=True, autoincrement=True)
    doc_id: Mapped[int] = mapped_column(
        BigInt,
        ForeignKey("documents.id", ondelete="CASCADE", onupdate="CASCADE"),
        nullable=False,
        index=True,
        comment="所属文档ID",
    )
    kb_id: Mapped[int] = mapped_column(BigInt, nullable=False, index=True)  # 冗余，便于按库过滤
    chunk_index: Mapped[int] = mapped_column(IntUnsigned, nullable=False, default=0)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    section_path: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    page_no: Mapped[int] = mapped_column(IntUnsigned, nullable=False, default=0)
    # ← 全项目唯一的向量映射纽带：与 FAISS 的 IndexIDMap2 自定义 id 一一对应
    # 建表脚本上是 UNIQUE KEY uk_faiss_id，这里同步声明 unique=True
    faiss_id: Mapped[int] = mapped_column(BigInt, nullable=False, unique=True)
    embedded: Mapped[int] = mapped_column(TinyInt, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False, comment="创建时间"
    )
