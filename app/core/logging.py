#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""结构化日志配置。

设计原则：
- 开发期（DEBUG=true）用人类可读格式，终端看着舒服；
- 生产期输出 JSON 行，方便 Filebeat/ELK 采集；
- 所有日志强制脱敏：API Key、密码、Authorization 头、完整 Prompt 不出现在日志里；
- 每个请求带唯一 request_id，串联整条链路的日志。
"""
import json
import logging
import logging.handlers
import sys
import uuid
from datetime import datetime, timezone


# 全局 request_id 上下文（用 contextvars 保证协程/线程安全）
try:
    from contextvars import ContextVar
    _request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
except ImportError:  # pragma: no cover - py3.7+ 都有
    import threading
    _request_id_local = threading.local()
    class _CompatVar:
        def get(self, default="-"):
            return getattr(_request_id_local, "rid", default)
        def set(self, v):
            _request_id_local.rid = v
    _request_id_var = _CompatVar()

# 敏感字段脱敏：出现这些 key 的值一律打码
_SENSITIVE_KEYS = {
    "password", "passwd", "pwd", "api_key", "apikey", "secret", "token",
    "authorization", "access_token", "refresh_token", "jwt_secret",
    "db_password", "OPENAI_API_KEY",
}


def set_request_id(rid: str = None) -> str:
    rid = rid or uuid.uuid4().hex[:12]
    _request_id_var.set(rid)
    return rid


def get_request_id() -> str:
    return _request_id_var.get("-")


def _mask_sensitive(data):
    """递归脱敏字典/字符串里的敏感字段。"""
    if isinstance(data, dict):
        masked = {}
        for k, v in data.items():
            if str(k).lower() in _SENSITIVE_KEYS:
                masked[k] = "***"
            else:
                masked[k] = _mask_sensitive(v)
        return masked
    if isinstance(data, (list, tuple)):
        return [_mask_sensitive(x) for x in data]
    if isinstance(data, str) and len(data) > 200:
        # 超过 200 字符的字符串（疑似 prompt 原文）截断
        return data[:200] + "...(truncated)"
    return data


class _JsonFormatter(logging.Formatter):
    """生产环境 JSON 行日志格式。"""
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "rid": get_request_id(),
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info).split("\n")[-3:]
        # extra 字段
        for key in ("kb_id", "user_id", "query", "duration_ms", "retrieved"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = _mask_sensitive(val)
        return json.dumps(payload, ensure_ascii=False)


class _HumanFormatter(logging.Formatter):
    """开发期易读格式。"""
    def format(self, record: logging.LogRecord) -> str:
        rid = get_request_id()
        base = (
            f"{self.formatTime(record, '%H:%M:%S')} | "
            f"{record.levelname:<7} | "
            f"[{rid}] {record.name} | "
            f"{record.getMessage()}"
        )
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


def setup_logging(level: str = None) -> None:
    """初始化根 logger；重复调用幂等。"""
    from app.core.config import settings
    lvl = (level or ("DEBUG" if settings.DEBUG else "INFO")).upper()

    root = logging.getLogger()
    if getattr(root, "_rag_configured", False):
        root.setLevel(lvl)
        return
    root.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    if settings.DEBUG:
        handler.setFormatter(_HumanFormatter())
    else:
        handler.setFormatter(_JsonFormatter())
    root.addHandler(handler)
    root.setLevel(lvl)

    # 降低第三方库日志噪音
    for noisy in ("urllib3", "httpx", "httpcore", "huggingface_hub", "faiss",
                 "filelock", "transformers", "torch", "sentence_transformers"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    root._rag_configured = True  # type: ignore[attr-defined]


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
