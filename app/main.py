#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FastAPI 应用装配入口。

装配顺序：中间件 → 业务异常处理器 → 路由 → 静态目录 → 首页。
静态目录与首页用绝对路径（BASE_DIR），与从哪个目录启动无关——
否则 uvicorn 从别处启动时会找不到 static/ 与 templates/。
"""
import logging
import time
import traceback
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import auth, chat, doc, eval as eval_api, kb
from app.core.config import BASE_DIR, settings
from app.core.db import init_db
from app.core.exceptions import AppError
from app.core.faiss_store import get_store
from app.core.logging import get_logger, set_request_id, setup_logging

setup_logging()
logger = get_logger(__name__)

app = FastAPI(
    title="RAG 知识库问答系统",
    version="0.2.0",
    description="MySQL 存原文与元数据 / FAISS 存向量 / BGE-M3 嵌入 / 混合检索 + 重排 + 引用溯源",
)


# ---------- 中间件 ----------
@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    """给每个请求分配 request_id、记录耗时与状态码、统一异常兜底。"""
    rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    set_request_id(rid)
    start = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception as exc:  # noqa: BLE001 - 全局兜底，不让裸 500 暴露堆栈给前端
        duration_ms = (time.perf_counter() - start) * 1000
        logger.error(
            "未捕获异常 %s %s → 500 (%.1fms): %s\n%s",
            request.method, request.url.path, duration_ms, exc,
            "".join(traceback.format_exception(exc)),
        )
        response = JSONResponse(
            status_code=500,
            content={"code": "INTERNAL_ERROR", "message": "服务内部错误，请稍后重试"},
        )

    duration_ms = (time.perf_counter() - start) * 1000
    response.headers["X-Request-ID"] = rid
    # 仅对 /api/ 路径打印访问日志，静态资源/首页不打
    if request.url.path.startswith("/api/"):
        logger.info(
            "%s %s → %s (%.1fms)",
            request.method, request.url.path, response.status_code, duration_ms,
        )
    return response


# CORS：DEBUG 放开 "*" 方便本地调试；生产严格按配置源列表放行
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=not (settings.DEBUG and "*" in settings.cors_origin_list),
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    max_age=600,
)


# ---------- 异常处理器 ----------
@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    """统一业务异常 → JSON：{code, message}，前端按 code 判断处理方式。"""
    log_fn = logger.warning if exc.status < 500 else logger.error
    log_fn("业务异常 [%s] %s → %d: %s", exc.code, request.url.path, exc.status, exc.message)
    return JSONResponse(
        status_code=exc.status,
        content={"code": exc.code, "message": exc.message},
    )


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    """FastAPI 参数校验错误（Pydantic）统一返回业务格式。"""
    errors = exc.errors()
    msg = "；".join(
        f"{'.'.join(str(loc) for loc in e.get('loc', [])[1:])}: {e.get('msg','')}"
        for e in errors[:3]
    ) or "参数校验失败"
    logger.warning("参数校验失败 %s: %s", request.url.path, msg)
    return JSONResponse(
        status_code=400,
        content={"code": "VALIDATION_ERROR", "message": msg},
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """把 Starlette/路由层抛出的 HTTPException（如 404/405）统一格式。"""
    if exc.status_code == 404 and not request.url.path.startswith("/api/"):
        # 前端单页应用 history 路由：非 /api/ 的 404 返回 index.html
        return FileResponse(str(TEMPLATES_DIR / "index.html"))
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": f"HTTP_{exc.status_code}", "message": str(exc.detail or "")},
    )


# ---------------- 生命周期 ----------------
@app.on_event("startup")
def on_startup():
    """启动时初始化数据库表 + 引导 FAISS 游标，确保一启动就能用。"""
    try:
        init_db()
        logger.info("数据库表结构校验完成")
    except Exception as exc:  # noqa: BLE001
        # 启动期数据库没起来（如 MySQL 还没启动）不要直接崩溃——demo 时常见，
        # 让健康检查告知状态，等 MySQL 启动后再用也不影响访问首页。
        logger.error("数据库初始化失败（可能是 MySQL 未启动）：%s", exc)

    try:
        from app.core.db import session_scope
        from sqlalchemy import func, select
        from app.models.chunk import Chunk
        store = get_store()
        with session_scope() as db:
            db_max = db.scalar(select(func.max(Chunk.faiss_id))) or -1
        store.sync_id_cursor_with_db(db_max)
        logger.info(
            "FAISS 索引加载完成，类型=%s，向量总数=%d，下一个faiss_id=%d",
            store.index_type, store.ntotal, store._next_auto_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("FAISS 索引加载失败：%s", exc)


# ---------------- 路由 ----------------
app.include_router(auth.router)
app.include_router(kb.router)
app.include_router(doc.router)
app.include_router(chat.router)
app.include_router(eval_api.router)


# ---------------- 静态资源与首页 ----------------
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def index():
    """单页应用入口。"""
    return FileResponse(str(TEMPLATES_DIR / "index.html"))


@app.get("/healthz", include_in_schema=False)
def healthz(request: Request):
    """健康检查接口：返回应用、数据库、FAISS 三项状态。
    部署/容器编排的 livenessProbe/readinessProbe 直接打这个地址。
    """
    status = {"status": "ok", "version": app.version, "rid": set_request_id()}
    http_status = 200

    # MySQL 状态
    try:
        from app.core.db import session_scope
        from sqlalchemy import text
        with session_scope() as db:
            db.execute(text("SELECT 1"))
        status["mysql"] = "ok"
    except Exception as exc:  # noqa: BLE001
        status["mysql"] = f"error: {exc.__class__.__name__}"
        status["status"] = "degraded"
        http_status = 503

    # FAISS 状态
    try:
        store = get_store()
        status["faiss"] = {"index_type": store.index_type, "ntotal": store.ntotal}
    except Exception as exc:  # noqa: BLE001
        status["faiss"] = f"error: {exc.__class__.__name__}"
        status["status"] = "degraded"
        http_status = 503

    return JSONResponse(status_code=http_status, content=status)
