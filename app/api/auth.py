#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""认证接口：注册、登录、当前用户。

接口层只做参数校验与调用服务，不掺业务判断。
"""
from fastapi import APIRouter

from app.api.deps import CurrentUser, DBSession
from app.schemas.auth import LoginIn, RegisterIn, TokenOut, UserOut
from app.services import user_service

router = APIRouter(prefix="/api/auth", tags=["认证"])


@router.post("/register", response_model=TokenOut, summary="注册并直接登录")
def register(payload: RegisterIn, db: DBSession):
    user = user_service.register(db, payload)
    return TokenOut(token=user_service.issue_token(user), user=UserOut.model_validate(user))


@router.post("/login", response_model=TokenOut, summary="登录换令牌")
def login(payload: LoginIn, db: DBSession):
    user = user_service.authenticate(db, payload.username, payload.password)
    return TokenOut(token=user_service.issue_token(user), user=UserOut.model_validate(user))


@router.get("/me", response_model=UserOut, summary="当前登录用户")
def me(user: CurrentUser):
    return UserOut.model_validate(user)
