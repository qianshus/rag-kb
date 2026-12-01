#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""users 表：账号与密码哈希。"""
from typing import Optional

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, BigInt, TimestampMixin, TinyInt


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInt, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    nickname: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    email: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    status: Mapped[int] = mapped_column(TinyInt, nullable=False, default=1)  # 1正常 0停用
    last_login_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True, comment="最近登录时间"
    )

    # TODO: 关系 —— knowledge_bases / conversations
