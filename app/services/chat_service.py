#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""问答业务：会话管理 + 串起检索与生成。

会话模型：一个会话绑定一个知识库（一会话一库），历史消息作为上下文喂给
生成层，用于指代消解（"它怎么配置"这类追问要靠历史补全主语）。

落库时机：助手消息必须在流式响应结束前提交。若放在客户端断开之后写，
用户关页面 / 切网络就会静默丢库，表现为"这条回答刷新后不见了"。
"""
import logging
import time
from typing import Dict, Iterator, List

from sqlalchemy import select

from app.core.db import session_scope
from app.core.exceptions import NotFoundError
from app.models.conversation import Conversation
from app.models.message import Message, MessageRole
from app.services import kb_service, qa_service

logger = logging.getLogger(__name__)

# 喂给模型的历史轮数上限。太长会把上下文窗口挤爆、还拖慢首字延迟；
# 作品集场景下 10 条（约 5 轮）足够覆盖常见指代。
HISTORY_LIMIT = 10

# 引用片段截断长度：只用于前端卡片展示，不参与生成
SNIPPET_LEN = 160


# ---------------------------------------------------------------- 工具
def _gen_title(question: str) -> str:
    """取问句前 20 字做会话标题。不额外调模型，省 token 也省一次往返。"""
    q = (question or "").strip().replace("\n", " ")
    if not q:
        return "新对话"
    return q[:20] + "…" if len(q) > 20 else q


def _role_value(role) -> str:
    """Message.role 读回来可能是枚举成员，统一成小写字符串给前端。"""
    return role.value if isinstance(role, MessageRole) else str(role)


def _source_out(ctx: dict, ref_index=None) -> dict:
    """把检索/引用来源映射成前端要的 SourceItem 形状。

    ref_index 是模型正文里 [n] 的编号（1 基）。前端用它把"正文角标"和
    "引用卡片"的编号严格对上——只按列表顺序编号，在只引用了部分来源时
    会出现 [3] 落到第 2 张卡片的错位。
    """
    ridx = int(ref_index if ref_index is not None else (ctx.get("ref_index") or 0))
    return {
        "doc_id": int(ctx.get("doc_id") or 0),
        "doc_title": ctx.get("file_name") or ctx.get("doc_title") or "",
        "chunk_id": int(ctx.get("chunk_id") or 0),
        "page_no": int(ctx.get("page") or ctx.get("page_no") or 0),
        "score": round(float(ctx.get("score") or 0.0), 4),
        "snippet": (ctx.get("content") or ctx.get("snippet") or "")[:SNIPPET_LEN],
        "ref_index": ridx,
    }


def _get_or_create_conversation(db, user_id: int, kb, conversation_id) -> Conversation:
    """取会话或新建。会话必须属于当前用户且绑定同一个知识库，否则一律按不存在处理。"""
    if conversation_id:
        conv = db.get(Conversation, int(conversation_id))
        if (
            conv is None
            or conv.user_id != user_id
            or conv.kb_id != kb.id
            or conv.deleted
        ):
            raise NotFoundError(f"会话 {conversation_id} 不存在")
        return conv

    conv = Conversation(
        user_id=user_id, kb_id=kb.id, title="新对话", msg_count=0, deleted=0
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


def _history(db, conv_id: int, limit: int = HISTORY_LIMIT) -> List[dict]:
    """取最近 limit 条消息，按时间正序（旧→新）返回。

    首条若是 assistant（历史被截断成半对），丢掉，保证喂给模型的是
    「user 开头、user/assistant 交替」的合法序列。
    """
    rows = list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conv_id)
            .order_by(Message.id.desc())
            .limit(limit)
        ).all()
    )
    rows.reverse()
    while rows and _role_value(rows[0].role) != MessageRole.USER.value:
        rows.pop(0)
    return [{"role": _role_value(m.role), "content": m.content} for m in rows]


def _save_message(db, conv: Conversation, role: str, content: str,
                  sources=None, latency_ms: int = 0) -> Message:
    """落库一条消息，并同步会话的消息计数与更新时间。"""
    msg = Message(
        conversation_id=conv.id,
        role=MessageRole(role),
        content=content or "",
        sources=sources or None,
        latency_ms=int(latency_ms or 0),
    )
    db.add(msg)
    conv.msg_count = int(conv.msg_count or 0) + 1
    db.commit()
    db.refresh(msg)
    db.refresh(conv)
    return msg


def _title_if_first_turn(db, conv: Conversation, question: str) -> None:
    """首轮问句到达时把标题从"新对话"改成问句前 20 字。"""
    if (conv.msg_count or 0) == 0 and conv.title in ("", "新对话"):
        conv.title = _gen_title(question)
        db.commit()
        db.refresh(conv)


# ---------------------------------------------------------------- 流式问答
def chat_stream(user_id: int, payload) -> Iterator[Dict]:
    """SSE 流式问答。事件序列：title → sources → delta… → done（或 error）。

    注意：本函数自带数据库会话（session_scope），不用接口层注入的那个。
    原因见 app/api/chat.py 注释——StreamingResponse 的生成器执行时，
    请求级依赖注入的会话可能已被关闭。
    """
    with session_scope() as db:
        kb = kb_service.get_kb(db, user_id, payload.kb_id)
        conv = _get_or_create_conversation(db, user_id, kb, payload.conversation_id)
        _title_if_first_turn(db, conv, payload.question)
        history = _history(db, conv.id)
        _save_message(db, conv, "user", payload.question)

        conv_id, title, kb_id, top_k = conv.id, conv.title, kb.id, kb.top_k

    # 会话信息先推给前端：新建会话时前端要立刻拿到 id 才能继续追问
    yield {"type": "title", "conversation_id": conv_id, "title": title}

    started = time.perf_counter()
    contexts: List[dict] = []
    final: Dict = {}

    try:
        for ev in qa_service.answer_stream(
            kb_id=kb_id, question=payload.question, history=history, top_k=top_k
        ):
            etype = ev.get("type")
            if etype == "contexts":
                contexts = ev.get("contexts") or []
                yield {"type": "sources", "sources": [_source_out(c, i) for i, c in enumerate(contexts, 1)]}
            elif etype == "delta":
                yield {"type": "delta", "text": ev.get("text", "")}
            elif etype == "done":
                final = ev
            elif etype == "error":
                yield {"type": "error", "message": ev.get("msg", "生成失败")}
                return
    except Exception as exc:                     # noqa: BLE001 兜底，别让流半路断掉
        logger.exception("流式问答异常")
        yield {"type": "error", "message": f"服务异常：{exc}"}
        return

    latency_ms = int((time.perf_counter() - started) * 1000)
    answer = final.get("answer") or qa_service.REFUSAL_MESSAGE
    refused = bool(final.get("refused"))
    # 把模型标在正文里的 [n] 映射回真实来源；ref_index 与 contexts 下标一一对应
    cited = []
    for s in (final.get("sources") or []):
        ref_index = int(s.get("ref_index") or 0)
        idx = ref_index - 1
        ctx = contexts[idx] if 0 <= idx < len(contexts) else s
        cited.append(_source_out(ctx, ref_index) if ctx else _source_out(s, ref_index))

    # 落库必须发生在客户端收到 done 之前；这里先把数据写进去
    with session_scope() as db:
        conv = db.get(Conversation, conv_id)
        _save_message(db, conv, "assistant", answer, sources=cited, latency_ms=latency_ms)

    yield {
        "type": "done",
        "conversation_id": conv_id,
        "title": title,
        "refused": refused,
        "answer": answer,
        "sources": cited,
        "latency_ms": latency_ms,
    }


# ---------------------------------------------------------------- 一次性问答
def chat(user_id: int, payload) -> Dict:
    """非流式问答，一次性返回完整答复与引用。"""
    with session_scope() as db:
        kb = kb_service.get_kb(db, user_id, payload.kb_id)
        conv = _get_or_create_conversation(db, user_id, kb, payload.conversation_id)
        _title_if_first_turn(db, conv, payload.question)
        history = _history(db, conv.id)
        _save_message(db, conv, "user", payload.question)
        conv_id, title, kb_id, top_k = conv.id, conv.title, kb.id, kb.top_k

    started = time.perf_counter()
    result = qa_service.answer(kb_id=kb_id, question=payload.question, history=history, top_k=top_k)
    latency_ms = int((time.perf_counter() - started) * 1000)

    # qa_service 的 sources 只有被引用的条目，需要从 retrieval_contexts 补全文
    ctx_by_chunk = {c.get("chunk_id"): c for c in (result.retrieval_contexts or [])}
    cited = []
    for s in (result.sources or []):
        ctx = ctx_by_chunk.get(s.get("chunk_id"), s)
        cited.append(_source_out(ctx, int(s.get("ref_index") or 0)))

    with session_scope() as db:
        conv = db.get(Conversation, conv_id)
        _save_message(db, conv, "assistant", result.answer, sources=cited, latency_ms=latency_ms)

    return {
        "conversation_id": conv_id,
        "title": title,
        "answer": result.answer,
        "sources": cited,
        "refused": result.refused,
        "latency_ms": latency_ms,
    }


# ---------------------------------------------------------------- 会话管理
def list_conversations(db, user_id: int, kb_id: int) -> List[Conversation]:
    """会话列表：按更新时间倒序，软删除的不返回。"""
    kb_service.get_kb(db, user_id, kb_id)        # 顺带做归属校验
    return list(
        db.scalars(
            select(Conversation)
            .where(
                Conversation.user_id == user_id,
                Conversation.kb_id == kb_id,
                Conversation.deleted == 0,
            )
            .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
        ).all()
    )


def get_messages(db, user_id: int, conv_id: int) -> List[Message]:
    """会话详情：返回全部消息（时间正序）。"""
    conv = db.get(Conversation, int(conv_id))
    if conv is None or conv.user_id != user_id or conv.deleted:
        raise NotFoundError(f"会话 {conv_id} 不存在")
    return list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.id.asc())
        ).all()
    )


def delete_conversation(db, user_id: int, conv_id: int) -> Dict:
    """软删除会话。消息不删，便于日后做语料回流。"""
    conv = db.get(Conversation, int(conv_id))
    if conv is None or conv.user_id != user_id:
        raise NotFoundError(f"会话 {conv_id} 不存在")
    conv.deleted = 1
    db.commit()
    return {"conversation_id": conv.id, "deleted": True}
