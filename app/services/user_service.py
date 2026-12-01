#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用户业务逻辑：注册、登录、令牌签发。

密码只在 security.hash_password 里做 bcrypt 哈希，任何一层都不落明文。
登录失败统一回"用户名或密码错误"，不区分"用户不存在"与"密码错误"，
避免被用来枚举已注册用户名。
"""
from datetime import datetime

from sqlalchemy import select

from app.core.config import settings
from app.core.exceptions import UnauthorizedError, ValidationError
from app.core.security import create_access_token, hash_password, verify_password
from app.models.user import User


def _validate_password_strength(password: str) -> None:
    """密码强度校验：最小长度 + 弱口令黑名单。"""
    if not password or len(password) < settings.PASSWORD_MIN_LENGTH:
        raise ValidationError(f"密码长度不能少于 {settings.PASSWORD_MIN_LENGTH} 位")
    if password.lower() in settings.password_blacklist:
        raise ValidationError("该密码过于简单，请换一个更安全的密码")


def get_by_username(db, username: str) -> User | None:
    username = (username or "").strip()
    if not username:
        return None
    return db.scalar(select(User).where(User.username == username))


def register(db, payload) -> User:
    """注册新用户。用户名唯一，冲突时给明确提示（不是枚举风险，注册本就要告知）。"""
    username = (payload.username or "").strip()
    if not username:
        raise ValidationError("用户名不能为空")
    if len(username) < 3 or len(username) > 32:
        raise ValidationError("用户名长度需在 3~32 位之间")
    if get_by_username(db, username) is not None:
        raise ValidationError("用户名已存在，换一个试试")

    _validate_password_strength(payload.password)

    user = User(
        username=username,
        password_hash=hash_password(payload.password),
        nickname=(payload.nickname or "").strip() or username,
        status=1,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def authenticate(db, username: str, password: str) -> User:
    """校验账号密码，成功则刷新 last_login_at 并返回用户。"""
    user = get_by_username(db, username)
    # 注意：即便 user 为 None 也要走完校验分支的语义；这里直接统一报错，
    # 不把"用户不存在"与"密码错误"分开，防用户名枚举。
    if user is None or not verify_password(password or "", user.password_hash):
        raise UnauthorizedError("用户名或密码错误")
    if user.status != 1:
        raise UnauthorizedError("账号已停用，请联系管理员")

    user.last_login_at = datetime.now()
    db.commit()
    db.refresh(user)
    return user


def issue_token(user: User) -> str:
    """签发 JWT。令牌里只放 user_id，权限一律以数据库为准，不做令牌内缓存。"""
    return create_access_token(user.id)
