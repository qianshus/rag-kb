#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文档业务逻辑：上传、秒传、入库、删除。

上传走同步入库：作品集场景下同步更好调试——上传完立刻能看到分块数与状态，
不用为了一个后台队列引入 Celery/Redis。要改成异步，只需把最后那句
pipeline.ingest_document 换成投递任务即可，前面的校验与落盘逻辑不用动。
"""
import logging
from pathlib import Path
from typing import List

from sqlalchemy import func, select

from app.core.config import settings
from app.core.exceptions import NotFoundError
from app.core.faiss_store import get_store
from app.models.chunk import Chunk
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.services import kb_service
from app.services.ingest import pipeline
from app.utils.file import safe_filename, sha256_of, validate_upload, verify_content_type

logger = logging.getLogger(__name__)

# 读文件头用于魔数嗅探的字节数，够判定所有支持的类型
SNIFF_BYTES = 4096


def _read_upload(upload_file) -> tuple:
    """兼容 FastAPI UploadFile 与普通文件对象，返回 (原始文件名, bytes)。"""
    filename = getattr(upload_file, "filename", "") or ""
    file_obj = getattr(upload_file, "file", None)
    if file_obj is not None:
        file_obj.seek(0)
        data = file_obj.read()
    else:
        data = upload_file.read()
    if isinstance(data, str):
        data = data.encode("utf-8")
    return filename, data


def upload(db, user_id: int, kb_id: int, upload_file) -> dict:
    """校验类型与大小 → 算 SHA-256 → 命中则秒传 → 落盘 → 入库。"""
    kb = kb_service.get_kb(db, user_id, kb_id)

    raw_name, data = _read_upload(upload_file)
    filename = safe_filename(raw_name)

    # 三道校验：扩展名 → 大小 → 文件头魔数（防改名伪装）
    ext = validate_upload(
        filename, len(data), settings.allowed_extension_list, settings.MAX_UPLOAD_MB
    )
    # 必须传完整 data：OOXML（docx/xlsx/pptx）是 zip 容器，只对比文件头无法区分
    # 具体类型，必须打开内部结构校验（word/document.xml 等）。若只传头部，
    # verify_content_type 会在 full_data is None 时直接放行，等于漏掉这层校验，
    # 放过"exe 改名 + 伪造 zip 头"的伪装文件。
    verify_content_type(ext, data[:SNIFF_BYTES], data)

    file_hash = sha256_of(data)
    existing = db.scalars(
        select(Document).where(Document.kb_id == kb.id, Document.file_hash == file_hash)
    ).first()
    if existing is not None and existing.status == "indexed":
        return {
            "doc_id": existing.id,
            "status": existing.status,
            "duplicated": True,
            "message": "文件内容与已有文档一致，已秒传",
        }

    # 落盘：文件名前缀哈希，既去重又能一眼看出是同一份文件
    target_dir = Path(settings.UPLOAD_DIR) / str(kb.id)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{file_hash[:8]}_{filename}"
    target.write_bytes(data)

    if existing is not None:
        # 上次入库中断（状态停在 pending/parsing/embedding）或失败后留下的记录。
        # uk_kb_hash 是 (kb_id, file_hash) 唯一键，同一份文件不允许再插一条，
        # 必须复用原记录重入；否则第二次运行必然报 1062 Duplicate entry，
        # 表现就是"这个脚本只能跑一次"。
        doc = existing
        doc.filename = filename
        doc.file_type = ext
        doc.file_size = len(data)
        doc.file_path = str(target)
        doc.status = "pending"
        doc.error_msg = ""
        resumed = True
    else:
        doc = Document(
            kb_id=kb.id,
            filename=filename,
            file_type=ext,
            file_size=len(data),
            file_path=str(target),
            file_hash=file_hash,
            status="pending",
        )
        db.add(doc)
        resumed = False

    db.commit()
    db.refresh(doc)

    try:
        chunk_count = pipeline.ingest_document(doc)
        # 先结束本会话的读事务再 refresh。
        # 入库在 pipeline 自己的会话里提交，而 MySQL 默认隔离级别是 REPEATABLE READ：
        # 本会话的事务只要没结束，读到的就还是它开始那一刻的快照，
        # 状态会一直停在 pending，refresh 也刷不出 indexed。
        db.commit()
        db.refresh(doc)
        logger.info("文档 %s 入库成功，分块 %s 个", doc.id, chunk_count)
        prefix = "重新入库完成" if resumed else "入库完成"
        return {
            "doc_id": doc.id,
            "status": doc.status,
            "duplicated": False,
            "resumed": resumed,
            "message": f"{prefix}，共 {chunk_count} 个分块",
        }
    except Exception as exc:
        # 失败不抛给前端：把状态与原因落到 documents 表，前端轮询即可看到
        logger.exception("文档 %s 入库失败", doc.id)
        db.rollback()
        db.refresh(doc)
        return {
            "doc_id": doc.id,
            "status": doc.status or "failed",
            "duplicated": False,
            "message": f"入库失败：{exc}",
        }


def get_doc(db, user_id: int, doc_id: int) -> Document:
    """取文档并校验归属：join 知识库确认属于当前用户。"""
    doc = db.scalars(
        select(Document)
        .join(KnowledgeBase, Document.kb_id == KnowledgeBase.id)
        .where(Document.id == doc_id, KnowledgeBase.user_id == user_id)
    ).first()
    if doc is None:
        raise NotFoundError(f"文档 {doc_id} 不存在")
    return doc


def list_docs(db, user_id: int, kb_id: int) -> List[Document]:
    kb_service.get_kb(db, user_id, kb_id)     # 顺带做归属校验
    return list(
        db.scalars(select(Document).where(Document.kb_id == kb_id).order_by(Document.id.desc())).all()
    )


def _recount_kb(db, kb) -> None:
    """按实际条数重算知识库的冗余计数。

    不用增量加减：中断重入、失败回滚、重复删除都会让计数永久漂移，
    而这两列只用于列表展示，重算的代价可以忽略。
    """
    if kb is None:
        return
    kb.chunk_count = int(
        db.scalar(select(func.count()).select_from(Chunk).where(Chunk.kb_id == kb.id)) or 0
    )
    kb.doc_count = int(
        db.scalar(
            select(func.count()).select_from(Document).where(
                Document.kb_id == kb.id, Document.status == "indexed"
            )
        ) or 0
    )


def delete_doc(db, user_id: int, doc_id: int) -> dict:
    """先按 faiss_id 从索引移向量，再删数据库记录。顺序不可反。"""
    doc = get_doc(db, user_id, doc_id)

    faiss_ids = list(db.scalars(select(Chunk.faiss_id).where(Chunk.doc_id == doc.id)).all())
    removed = get_store().remove(faiss_ids) if faiss_ids else 0

    kb = db.get(KnowledgeBase, doc.kb_id)

    try:
        Path(doc.file_path).unlink(missing_ok=True)
    except OSError:
        logger.warning("删除原文件失败：%s", doc.file_path)

    db.delete(doc)          # MySQL 外键 ON DELETE CASCADE 会一并清掉 chunks
    db.commit()

    _recount_kb(db, kb)
    db.commit()

    logger.info("删除文档 %s，清理向量 %s 条", doc_id, removed)
    return {"doc_id": doc_id, "removed_vectors": removed}


def purge_kb(db, user_id: int, kb_id: int) -> dict:
    """清空知识库下的全部文档、分块与向量，返回清理统计。

    用途之一是让演示脚本可以反复跑：先清空上次残留，
    每次的分块数与检索结果才稳定可复现，断言不会因为历史数据失败。
    """
    kb = kb_service.get_kb(db, user_id, kb_id)
    docs = list(db.scalars(select(Document).where(Document.kb_id == kb_id)).all())

    faiss_ids = [
        int(x) for x in db.scalars(select(Chunk.faiss_id).where(Chunk.kb_id == kb_id)).all()
    ]
    removed = get_store().remove(faiss_ids) if faiss_ids else 0

    for doc in docs:
        try:
            Path(doc.file_path).unlink(missing_ok=True)
        except OSError:
            logger.warning("删除原文件失败：%s", doc.file_path)
        db.delete(doc)      # 级联清掉 chunks
    db.commit()

    _recount_kb(db, kb)
    db.commit()

    # purge 后必须把 FAISS 游标与数据库剩余的 max(faiss_id) 对齐：
    # 如果其他 kb 还有 chunk 记录（例如用户并行建了多个知识库），游标不能从 0 起。
    from app.models.chunk import Chunk as _Chunk
    from sqlalchemy import func as _func
    remaining_max = db.scalar(select(_func.max(_Chunk.faiss_id)))
    get_store().sync_id_cursor_with_db(int(remaining_max) if remaining_max is not None else -1)

    logger.info("清空知识库 %s：文档 %s 份，向量 %s 条", kb_id, len(docs), removed)
    return {"kb_id": kb_id, "documents": len(docs), "vectors": removed}
