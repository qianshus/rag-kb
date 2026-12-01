#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""问答接口：SSE 流式问答 + 会话管理。

SSE 编码红线：正文必须逐行、逐条 encode 成 "data: xxx\n\n"。直接把带换行的
文本塞进一条 data 里，只有第一行能被浏览器收到，后面全被当成分隔符吃掉——
表现就是"AI 回复只要换行，后面内容全丢"。这里统一用 json.dumps 把载荷压成
单行，结构上杜绝该问题。
"""
import json
from typing import Iterator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser, DBSession
from app.core.exceptions import AppError
from app.schemas.chat import ChatRequest, ChatResponse, ConversationOut, MessageOut
from app.services import chat_service, kb_service

router = APIRouter(prefix="/api/chat", tags=["问答"])


def _sse(event: str, payload: dict) -> str:
    """把一条事件编码成 SSE 帧。json.dumps 保证载荷里没有裸换行。"""
    data = json.dumps(payload, ensure_ascii=False)
    return f"event: {event}\ndata: {data}\n\n"


@router.post("/stream", summary="SSE 流式问答")
def chat_stream(payload: ChatRequest, user: CurrentUser, db: DBSession):
    """事件序列：title → sources → delta… → done（异常时为 error）。

    这里先用注入的 db 校验知识库归属，让"库不存在"能以标准 404 JSON 返回，
    而不是等流开了才在流里报错；真正的生成在 chat_service 里用自己的会话。
    """
    kb_service.get_kb(db, user.id, payload.kb_id)

    def event_gen() -> Iterator[str]:
        try:
            for ev in chat_service.chat_stream(user.id, payload):
                yield _sse(ev.get("type", "message"), ev)
        except AppError as exc:
            yield _sse("error", {"code": exc.code, "message": exc.message})
        except Exception as exc:                     # noqa: BLE001
            yield _sse("error", {"message": f"服务异常：{exc}"})

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",       # 关掉 nginx 缓冲，否则流会被攒成一坨
        },
    )


@router.post("", response_model=ChatResponse, summary="非流式问答")
def chat(payload: ChatRequest, user: CurrentUser, db: DBSession):
    return chat_service.chat(user.id, payload)


@router.get("/conversations", response_model=list[ConversationOut], summary="会话列表")
def list_conversations(kb_id: int, user: CurrentUser, db: DBSession):
    return chat_service.list_conversations(db, user.id, kb_id)


@router.get(
    "/conversations/{conv_id}/messages",
    response_model=list[MessageOut],
    summary="会话详情",
)
def get_messages(conv_id: int, user: CurrentUser, db: DBSession):
    return chat_service.get_messages(db, user.id, conv_id)


@router.delete("/conversations/{conv_id}", summary="删除会话（软删除）")
def delete_conversation(conv_id: int, user: CurrentUser, db: DBSession):
    return chat_service.delete_conversation(db, user.id, conv_id)
