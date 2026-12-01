#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""认证与密码安全：bcrypt 密码哈希、JWT 签发与校验。

不用 passlib：passlib 1.7 配 bcrypt 4.x 会抛
"module 'bcrypt' has no attribute '__about__'"，结果不错但会刷警告。
直接用 bcrypt，没有这层兼容问题。
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
from jose import JWTError, jwt

from app.core.config import settings

_BCRYPT_ROUNDS = 12
_BCRYPT_MAX_BYTES = 72  # bcrypt 只取前 72 字节，超长要显式截断否则 4.x 直接报错


def _to_bytes(plain: str) -> bytes:
    return plain.encode("utf-8")[:_BCRYPT_MAX_BYTES]


def hash_password(plain: str) -> str:
    """生成 bcrypt 哈希。禁止任何环节存明文。"""
    return bcrypt.hashpw(_to_bytes(plain), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_to_bytes(plain), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(user_id: int) -> str:
    """签发 JWT，有效期 settings.JWT_EXPIRE_DAYS 天。"""
    expire = datetime.now(timezone.utc) + timedelta(days=settings.JWT_EXPIRE_DAYS)
    payload = {"user_id": user_id, "exp": expire}
    return jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256")


def decode_access_token(token: str) -> Optional[int]:
    """校验并解出 user_id；无效或过期返回 None。"""
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
        uid = payload.get("user_id")
        return int(uid) if uid is not None else None
    except (JWTError, TypeError, ValueError):
        return None
