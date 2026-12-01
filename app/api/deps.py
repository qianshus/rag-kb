#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FastAPI 依赖注入：数据库会话、当前登录用户。"""
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.exceptions import UnauthorizedError
from app.core.security import decode_access_token
from app.models.user import User


def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
    db: Session = Depends(get_db),
) -> User:
    """从 Authorization: Bearer <token> 解析当前用户。

    未登录 / 凭证无效统一抛 401（UnauthorizedError），前端收到 401 即回登录页。
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise UnauthorizedError("未登录或凭证缺失")
    user_id = decode_access_token(authorization.removeprefix("Bearer ").strip())
    if user_id is None:
        raise UnauthorizedError("凭证无效或已过期")
    user = db.get(User, user_id)
    if not user or user.status != 1:
        raise UnauthorizedError("账号不存在或已停用")
    return user


DBSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
