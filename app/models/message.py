#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""messages 表：消息正文与引用来源。

注意：本表按 init_db.sql 只有 created_at，没有 updated_at，故不继承 TimestampMixin。

role 用 ENUM('system','user','assistant')，与 SQL 的小写取值严格一致。
"""
import enum
from typing import Optional

from datetime import datetime

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, BigInt, IntUnsigned, MediumText


class MessageRole(str, enum.Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(BigInt, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(
        BigInt,
        ForeignKey("conversations.id", ondelete="CASCADE", onupdate="CASCADE"),
        nullable=False,
        index=True,
        comment="所属会话ID",
    )

    # values_callable 让数据库按枚举的 value（小写）存取，而不是按成员名（大写）
    role: Mapped[MessageRole] = mapped_column(
        Enum(MessageRole, values_callable=lambda cls: [e.value for e in cls]),
        nullable=False,
    )
    content: Mapped[str] = mapped_column(MediumText, nullable=False)  # MEDIUMTEXT，支持 Markdown
    sources: Mapped[Optional[list]] = mapped_column(
        JSON, nullable=True, comment="引用来源:[{doc_id,chunk_id,page_no,score}]"
    )
    token_usage: Mapped[int] = mapped_column(IntUnsigned, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(IntUnsigned, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False, comment="创建时间"
    )

    conversation = relationship("Conversation", back_populates="messages")
