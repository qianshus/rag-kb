#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""入库编排：把六步串起来，是入库链路的唯一入口。

调用方（doc_service）只调 ingest_document()，不关心内部有几步。

状态流转（与 init_db.sql 的注释一致）：
    pending → parsing → embedding → indexed / failed
异常时必须把 doc.status 置 failed 并写 error_msg，且把已写入的向量删掉——
否则会在 FAISS 里留下一批没有任何数据库记录指向的悬空向量，
既占空间又会在检索时被召回、指向不存在的原文。
"""
import logging

from sqlalchemy import delete, func, select

from app.core.db import SessionLocal
from app.core.exceptions import NotFoundError, ValidationError
from app.core.faiss_store import get_store
from app.models.chunk import Chunk as ChunkModel
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.services.ingest import cleaner, embedder, parser, splitter

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_SIZE = 512
DEFAULT_CHUNK_OVERLAP = 64


def _set_status(db, doc: Document, status: str, error_msg: str = None) -> None:
    """状态变更立即落库，便于前端轮询进度。"""
    doc.status = status
    if error_msg is not None:
        doc.error_msg = error_msg[:500]
    db.commit()


def _purge_existing_chunks(db, doc: Document) -> int:
    """清掉该文档已有的分块与向量，返回清掉的向量条数。

    入库会因中断或失败而重入（例如上次停在下载模型那一步，进程被杀）。
    chunks.faiss_id 上有唯一约束 uk_faiss_id，旧记录不先清掉，重入时写入
    新分块会直接撞唯一键——表现就是"第二次跑必然失败"。
    先移向量、再删记录，顺序与 delete_doc 一致，不能反，否则留下悬空向量。
    """
    faiss_ids = [
        int(x) for x in db.scalars(
            select(ChunkModel.faiss_id).where(ChunkModel.doc_id == doc.id)
        ).all()
    ]
    removed = 0
    if faiss_ids:
        removed = get_store().remove(faiss_ids)
        db.execute(delete(ChunkModel).where(ChunkModel.doc_id == doc.id))
        db.commit()
    doc.chunk_count = 0
    return removed


def _sync_faiss_cursor(db) -> None:
    """把 FAISS 自增游标与数据库对齐：取全表 MAX(faiss_id) 喂给 store。

    索引文件被手动删除、或多进程/多会话场景下，store 内存里的游标可能
    落后于数据库里已占用的 id——不做这一步，新入库会分配出重复 faiss_id，
    撞 uk_faiss_id 唯一键（Duplicate entry 'x' for key 'uk_faiss_id'）。
    """
    db_max = db.scalar(select(func.max(ChunkModel.faiss_id)))
    get_store().sync_id_cursor_with_db(int(db_max) if db_max is not None else -1)


def ingest_document(doc: Document) -> int:
    """处理一份文档，返回切出的分块数。"""
    doc_id = getattr(doc, "id", None)
    if not doc_id:
        raise ValidationError("文档尚未入库，缺少 id")

    db = SessionLocal()
    added_faiss_ids = []
    try:
        doc = db.get(Document, doc_id)
        if doc is None:
            raise NotFoundError(f"文档 {doc_id} 不存在")

        kb = db.get(KnowledgeBase, doc.kb_id)
        chunk_size = getattr(kb, "chunk_size", None) or DEFAULT_CHUNK_SIZE
        chunk_overlap = getattr(kb, "chunk_overlap", None)
        chunk_overlap = DEFAULT_CHUNK_OVERLAP if chunk_overlap is None else chunk_overlap

        # ---- 0. 幂等清理：中断/失败后的重入不能留下旧分块 ----
        # 入库前先把 FAISS 自增游标与数据库对齐：索引被删/其他 kb 留有旧 chunk
        # 都会让游标落后，对齐后再做任何 add 才能保证 faiss_id 全局不重复。
        _sync_faiss_cursor(db)

        # chunks.faiss_id 有唯一约束，旧记录不清掉，重入写新分块必撞唯一键
        purged = _purge_existing_chunks(db, doc)
        if purged:
            logger.info("文档 %s 重入，已清理旧向量 %s 条", doc_id, purged)

        # ---- 1/2. 解析 + 清洗 ----
        _set_status(db, doc, "parsing")
        _full_text, blocks = parser.parse(doc.file_path, doc.file_type)
        blocks = cleaner.clean_blocks(blocks)
        if not blocks:
            raise ValidationError("解析后没有可用文本，可能是扫描件或空文件")

        # ---- 3. 分块 ----
        chunks = splitter.split_blocks(blocks, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        if not chunks:
            raise ValidationError("分块结果为空，请检查分块参数")

        # ---- 4. 向量化 ----
        _set_status(db, doc, "embedding")
        vectors = embedder.embed_chunks([c.content for c in chunks])

        # ---- 5. 建索引：先拿到连续 faiss_id，顺序与 chunks 严格一一对应 ----
        store = get_store()
        added_faiss_ids = store.add(vectors)

        # ---- 6. 写 chunks 表并回写 faiss_id ----
        for chunk, faiss_id in zip(chunks, added_faiss_ids):
            db.add(
                ChunkModel(
                    doc_id=doc.id,
                    kb_id=doc.kb_id,
                    chunk_index=chunk.chunk_index,
                    content=chunk.content,
                    token_count=chunk.token_count,
                    section_path=chunk.section_path,
                    page_no=chunk.page_no,
                    faiss_id=int(faiss_id),
                    embedded=1,
                )
            )
        doc.chunk_count = len(chunks)
        doc.error_msg = ""
        doc.status = "indexed"
        db.commit()

        # 知识库冗余计数用实际条数重算，不做增量累加：
        # 中断重入、失败回滚都不会让计数漂移（增量写法漏减一次就永久偏大）
        if kb is not None:
            kb.chunk_count = int(
                db.scalar(
                    select(func.count()).select_from(ChunkModel).where(
                        ChunkModel.kb_id == doc.kb_id
                    )
                ) or 0
            )
            kb.doc_count = int(
                db.scalar(
                    select(func.count()).select_from(Document).where(
                        Document.kb_id == doc.kb_id, Document.status == "indexed"
                    )
                ) or 0
            )
            db.commit()

        logger.info("文档 %s 入库完成，共 %s 个分块", doc_id, len(chunks))
        return len(chunks)

    except Exception as exc:
        db.rollback()
        # 回滚向量：不能让 FAISS 里留下数据库查不到的悬空向量
        if added_faiss_ids:
            try:
                get_store().remove(added_faiss_ids)
            except Exception:
                logger.exception("回滚向量失败，索引中可能残留悬空向量")
        try:
            record = db.get(Document, doc_id)
            if record is not None:
                _set_status(db, record, "failed", str(exc))
        except Exception:
            db.rollback()
        raise
    finally:
        db.close()
