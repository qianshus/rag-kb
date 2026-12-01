#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模型基类：时间戳等公共字段。"""
from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.mysql import BIGINT as _MySQLBigInt
from sqlalchemy.dialects.mysql import INTEGER as _MySQLInt
from sqlalchemy.dialects.mysql import MEDIUMTEXT as _MySQLMediumText
from sqlalchemy.dialects.mysql import TINYINT as _MySQLTinyInt
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base  # noqa: F401  重新导出，方便子类统一从这里 import

# 与 init_db.sql 的 BIGINT UNSIGNED 严格对齐。
# 一边 UNSIGNED 一边有符号，外键会因类型不完全一致而建不起来（errno 3780），
# 而且 create_all 建出的表会与建表脚本不一致，排查起来很费时间。
BigInt = _MySQLBigInt(unsigned=True)

# 与 init_db.sql 逐列对齐时用的类型别名。集中定义，避免各模型里再散落 mysql 方言类型。
IntUnsigned = _MySQLInt(unsigned=True)     # INT UNSIGNED —— 各类计数、序号
TinyInt = _MySQLTinyInt()                  # TINYINT —— 0/1 状态位
MediumText = _MySQLMediumText()            # MEDIUMTEXT —— 消息正文（Markdown 可能很长）


class TimestampMixin:
    """创建/更新时间，由数据库自动维护。"""
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False, comment="创建时间"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(),
        nullable=False, comment="更新时间",
    )
