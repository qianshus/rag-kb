#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""认证相关出入参。"""
from pydantic import BaseModel, Field


class RegisterIn(BaseModel):
    """注册入参。密码长度下限在 schema 层就卡掉，不留给业务层补校验。"""
    username: str = Field(..., min_length=3, max_length=50)
    password: str = Field(..., min_length=6, max_length=64)
    nickname: str = Field("", max_length=50)


class LoginIn(BaseModel):
    username: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=1, max_length=64)


class UserOut(BaseModel):
    """对外输出绝不带 password_hash。"""
    id: int
    username: str
    nickname: str = ""

    model_config = {"from_attributes": True}


class TokenOut(BaseModel):
    """登录/注册成功后的返回：令牌 + 用户信息（省掉前端再调一次 /me）。"""
    token: str
    token_type: str = "Bearer"
    user: UserOut
