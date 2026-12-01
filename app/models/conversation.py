#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""conversations 表：会话，一个会话绑定一个知识库。"""
from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, BigInt, IntUnsigned, TimestampMixin, TinyInt


class Conversation(Base, TimestampMixin):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(BigInt, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInt,
        ForeignKey("users.id", ondelete="CASCADE", onupdate="CASCADE"),
        nullable=False,
        index=True,
        comment="所属用户ID",
    )
    kb_id: Mapped[int] = mapped_column(
        BigInt,
        ForeignKey("knowledge_bases.id", ondelete="CASCADE", onupdate="CASCADE"),
        nullable=False,
        comment="绑定的知识库ID（一会话一库）",
    )
    title: Mapped[str] = mapped_column(String(100), nullable=False, default="新对话")
    msg_count: Mapped[int] = mapped_column(IntUnsigned, nullable=False, default=0)
    deleted: Mapped[int] = mapped_column(TinyInt, nullable=False, default=0)  # 软删除

    messages = relationship(
        "Message", back_populates="conversation", lazy="selectin",
        order_by="Message.id",
    )

    def get_context_messages(self, limit: int) -> list:
        """取最近 limit 条消息，按时间正序返回（旧 → 新）。

        注意：Message / MessageRole 必须在方法内导入，避免与本模块循环依赖。
        也必须在方法内 import session_scope：模型层不应持有会话，用完即还。
        """
        from sqlalchemy import select

        from app.core.db import session_scope
        from app.models.message import Message, MessageRole

        with session_scope() as db:
            rows = list(
                db.scalars(
                    select(Message)
                    .where(Message.conversation_id == self.id)
                    .order_by(Message.id.desc())
                    .limit(limit)
                ).all()
            )
        rows.reverse()
        # 若第一条是 assistant（历史只留下半对），丢掉，保证首条是 user
        while rows and getattr(rows[0].role, "value", rows[0].role) != MessageRole.USER.value:
            rows.pop(0)
        return [
            {"role": getattr(m.role, "value", m.role), "content": m.content}
            for m in rows
        ]
