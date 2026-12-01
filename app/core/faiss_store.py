#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FAISS 索引的唯一读写入口。

约定：
- 向量用 IndexIDMap2 包一层，携带自定义 id；这个 id 就是 MySQL chunks.faiss_id。
- 为什么不用纯 IndexFlatIP：纯 Flat 的 id 是 0,1,2…顺序号，remove 之后其余
  向量的 id 会重排，与库里的 faiss_id 立刻错位；IDMap2 自定义 id 删除后不变。
- 写入与检索前都必须 L2 归一化，配合内积（IP）才等价于余弦相似度。
- 数量 <5 万用 flat；5 万~100 万用 hnsw；>100 万用 ivf。

一致性保证：
- 每次写入都是原子的：先写 .tmp 临时文件，fsync 后 os.replace 替换目标，
  避免进程崩溃留下半截文件；
- 跨进程文件锁（filelock）保证 uvicorn 多 worker 或脚本并发时不会同时写。
"""
import os
import threading
from typing import List, Optional, Tuple

import faiss
import numpy as np

from app.core.config import settings

# filelock 是纯 Python 跨进程文件锁，不依赖操作系统；未安装时退化为无锁（不报错）
try:
    from filelock import FileLock
    _HAS_FILELOCK = True
except ImportError:  # pragma: no cover - filelock 是软依赖
    FileLock = None
    _HAS_FILELOCK = False


class FaissStore:
    """向量索引封装。业务层只调 add() / search() / remove()，不直接碰 faiss 对象。"""

    def __init__(self, dim: int = None, index_type: str = None, path: str = None):
        self.dim = dim or settings.EMBED_DIM
        self.index_type = (index_type or settings.FAISS_INDEX_TYPE).lower()
        self.path = path or settings.FAISS_INDEX_PATH
        self._lock = threading.RLock()  # 可重入，save 在 add/remove 内部调用时不死锁
        self._file_lock = self._acquire_file_lock()
        self.index = self._load_or_init()
        # 自增 faiss_id 游标：必须同时大于「索引里现存的最大 id」与「数据库里
        # 现存的最大 faiss_id」，否则删了部分向量、但库里还留着其他文档/知识库
        # 的 chunk 记录时，下一次分配会重复，触发 uk_faiss_id 唯一键 1062。
        self._next_auto_id = self._max_index_id() + 1

    def _acquire_file_lock(self):
        """跨进程文件锁：同名索引文件对应同名 .lock，多 worker 启动时串行化加载。"""
        if not _HAS_FILELOCK:
            return None
        lock_path = self.path + ".lock"
        os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)
        lock = FileLock(lock_path, timeout=30)
        lock.acquire()
        return lock

    def _max_index_id(self) -> int:
        """当前索引里已有的最大自定义 id，空索引返回 -1（即下一个从 0 开始）。"""
        if self.index.ntotal == 0:
            return -1
        existing = faiss.vector_to_array(self.index.id_map)
        return int(existing.max())

    def sync_id_cursor_with_db(self, db_max_faiss_id: int) -> None:
        """启动/清空时把游标与数据库里的最大 faiss_id 对齐。"""
        with self._lock:
            floor = max(self._max_index_id(), int(db_max_faiss_id or -1))
            self._next_auto_id = floor + 1

    # ---------- 索引生命周期 ----------
    def _build_empty(self) -> faiss.Index:
        """按类型建空索引，统一用 IndexIDMap2 包一层以支持自定义 id。"""
        if self.index_type == "hnsw":
            base = faiss.IndexHNSWFlat(self.dim, 32, faiss.METRIC_INNER_PRODUCT)
            base.hnsw.efConstruction = 200
            base.hnsw.efSearch = 64
        elif self.index_type == "ivf":
            quantizer = faiss.IndexFlatIP(self.dim)
            base = faiss.IndexIVFFlat(quantizer, self.dim, 100, faiss.METRIC_INNER_PRODUCT)
            base.nprobe = 10
        else:
            base = faiss.IndexFlatIP(self.dim)
        return faiss.IndexIDMap2(base)

    def _load_or_init(self) -> faiss.Index:
        """有索引文件就加载，没有就建空索引。加载时做维度与完整性校验。"""
        if os.path.exists(self.path):
            try:
                index = faiss.read_index(self.path)
            except Exception as exc:
                # 损坏的索引文件不要静默回退为空索引（会让数据"看起来没了"），
                # 而是抛出明确错误提示用户用 rebuild 脚本恢复。
                raise RuntimeError(
                    f"FAISS 索引文件 {self.path} 损坏或不完整：{exc}。"
                    f"请执行 `python scripts/rebuild_index.py` 从 MySQL 原文重建。"
                ) from exc
            if index.d != self.dim:
                raise RuntimeError(
                    f"索引维度 {index.d} 与配置 {self.dim} 不符，请删除 {self.path} 后重建"
                )
            return index
        index = self._build_empty()
        self._write(index)
        return index

    def _write(self, index: faiss.Index) -> None:
        """原子写入：tmp → fsync → replace，避免进程崩溃留下半截文件。"""
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        tmp_path = self.path + ".tmp"
        faiss.write_index(index, tmp_path)
        # fsync 确保数据真正落盘，不只是写到 OS 缓冲区
        try:
            with open(tmp_path, "rb") as fp:
                os.fsync(fp.fileno())
        except OSError:
            pass
        os.replace(tmp_path, self.path)  # 原子替换，跨平台

    def save(self) -> None:
        """持久化，防止进程崩溃丢数据。"""
        with self._lock:
            self._write(self.index)

    # ---------- 读 ----------
    @property
    def ntotal(self) -> int:
        """当前向量总数。"""
        return self.index.ntotal

    def _next_id(self) -> int:
        """下一个可用 faiss_id。不再每次扫 id_map——游标已在 add/remove/sync 时维护。"""
        return self._next_auto_id

    def search(self, query_vec: np.ndarray, top_k: int) -> Tuple[np.ndarray, np.ndarray]:
        """检索，返回 (相似度分数, faiss_id)，均按分数降序；未命中位置为 -1。"""
        query = np.ascontiguousarray(np.atleast_2d(query_vec).astype(np.float32))
        faiss.normalize_L2(query)
        scores, ids = self.index.search(query, top_k)
        return scores[0], ids[0]

    def search_by_ids(
        self, query_vec: np.ndarray, allowed_ids, top_k: int
    ) -> Tuple[np.ndarray, np.ndarray]:
        """只在 allowed_ids 范围内检索，返回 (分数, faiss_id)。

        把权限过滤下推到索引内部：FAISS 只评估白名单里的向量。

        为什么不"多取候选、再在结果里筛"：所有知识库共用同一个索引时，
        他库那些和查询同样相似（甚至更相似）的向量会抢占返回列表的名额，
        把本库候选挤到列表之外——结果不是报错，而是静默少召回，事后极难
        定位。用 IDSelector 在索引层筛，召回名次与单一库场景完全一致。

        k 取 min(top_k, 白名单大小)：白名单比 top_k 还小时不会留下空位
        （空位会让 FAISS 用 -inf 填充并触发溢出告警）。
        """
        allowed = [int(x) for x in allowed_ids]
        if not allowed:
            return np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.int64)

        k = min(int(top_k), len(allowed))
        selector = faiss.IDSelectorBatch(np.asarray(allowed, dtype="int64"))
        query = np.ascontiguousarray(np.atleast_2d(query_vec).astype(np.float32))
        faiss.normalize_L2(query)
        scores, ids = self.index.search(
            query, k, params=faiss.SearchParameters(sel=selector)
        )
        return scores[0], ids[0]

    # ---------- 写 ----------
    def add(self, vectors: np.ndarray) -> List[int]:
        """批量写入，返回本次分配到的 faiss_id（连续区间），顺序与入参严格一致。

        返回的 id 顺序必须原样回写 MySQL，打乱就再也取不回正确原文。
        """
        vectors = np.ascontiguousarray(np.atleast_2d(vectors).astype(np.float32))
        faiss.normalize_L2(vectors)
        with self._lock:
            start = self._next_auto_id
            ids = np.arange(start, start + vectors.shape[0], dtype=np.int64)
            self.index.add_with_ids(vectors, ids)
            self._next_auto_id = start + vectors.shape[0]
            self._write(self.index)
        return ids.tolist()

    def remove(self, faiss_ids: List[int]) -> int:
        """按 id 删向量，返回删除条数。删文档时先调它，再删库记录，否则留悬空向量。

        删除后把游标拉回到 max(现存索引id, 数据库max_id)+1——不回退会留下空洞，
        但安全优先：即使外部误传了不存在的 id，也不能把游标退回去撞已存在的 id。
        """
        if not faiss_ids:
            return 0
        ids = np.asarray(faiss_ids, dtype=np.int64)
        with self._lock:
            removed = self.index.remove_ids(ids)
            # 不回退到被删的空洞：只在"删到比游标还高"的情况（理论上不会发生，
            # 因为所有 id 都是游标分配的连续段）时更新，否则保持游标继续单调递增。
            new_max = self._max_index_id()
            if new_max + 1 > self._next_auto_id:
                self._next_auto_id = new_max + 1
            self._write(self.index)
        return int(removed)

    def reconstruct(self, faiss_ids: List[int]) -> np.ndarray:
        """取出指定 id 的向量，用于索引类型迁移时导出。"""
        ids = np.asarray(faiss_ids, dtype=np.int64)
        return self.index.reconstruct_batch(ids)


# 进程内单例：索引只加载一次
_store: Optional[FaissStore] = None


def get_store() -> FaissStore:
    global _store
    if _store is None:
        _store = FaissStore()
    return _store
