#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一业务异常与错误码。"""


class AppError(Exception):
    """所有业务异常的基类。"""
    code = "APP_ERROR"
    status = 500
    message = "服务内部错误"

    def __init__(self, message: str = None):
        if message:
            self.message = message
        super().__init__(self.message)


class NotFoundError(AppError):
    code = "NOT_FOUND"
    status = 404
    message = "资源不存在"


class PermissionDeniedError(AppError):
    code = "FORBIDDEN"
    status = 403
    message = "无权访问"


class UnauthorizedError(AppError):
    """未登录 / 凭证无效 / 账号密码错误。前端收到 401 一律回登录页。"""
    code = "UNAUTHORIZED"
    status = 401
    message = "未登录或凭证已失效"


class ValidationError(AppError):
    code = "VALIDATION_ERROR"
    status = 400
    message = "参数校验失败"


class LLMError(AppError):
    code = "LLM_ERROR"
    status = 502
    message = "大模型调用失败"
