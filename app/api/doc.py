#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文档接口：上传、进度查询、列表、删除。

上传用同步 def（不用 async）：入库是 CPU/IO 密集的阻塞操作（解析 + 向量化），
写成 async 会把事件循环卡住，其他请求全部排队；同步 def 由 FastAPI 丢到
线程池执行，反而更稳。
"""
from fastapi import APIRouter, File, Form, UploadFile

from app.api.deps import CurrentUser, DBSession
from app.schemas.doc import DocOut, UploadResult
from app.services import doc_service

router = APIRouter(prefix="/api/doc", tags=["文档"])


@router.post("/upload", response_model=UploadResult, summary="上传文档并同步入库")
def upload_doc(
    user: CurrentUser,
    db: DBSession,
    file: UploadFile = File(..., description="pdf/docx/xlsx/pptx/md/txt/html"),
    kb_id: int = Form(..., description="目标知识库ID"),
):
    """类型按魔数校验（不只信扩展名）→ 算哈希命中则秒传 → 落盘 → 同步入库。"""
    return doc_service.upload(db, user.id, kb_id, file)


@router.get("", response_model=list[DocOut], summary="知识库下的文档列表")
def list_docs(kb_id: int, user: CurrentUser, db: DBSession):
    return doc_service.list_docs(db, user.id, kb_id)


@router.get("/{doc_id}", response_model=DocOut, summary="查文档处理进度")
def get_doc(doc_id: int, user: CurrentUser, db: DBSession):
    """前端轮询这个接口读 status：pending / parsing / embedding / indexed / failed。"""
    return doc_service.get_doc(db, user.id, doc_id)


@router.delete("/{doc_id}", summary="删文档：先移向量，再删记录")
def delete_doc(doc_id: int, user: CurrentUser, db: DBSession):
    return doc_service.delete_doc(db, user.id, doc_id)
