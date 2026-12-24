"""向量矩阵内存缓存与按需加载（docs/05 §4、docs/07 性能/并发）。"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable, Sequence

import numpy as np
from numpy.typing import NDArray

from cubby_library.errors import CubbyError
from cubby_library.storage.embeddings import load_model_vectors

FloatArray = NDArray[np.float32]


class LoadedVectors:
    """某模态/模型的全部向量矩阵（行按 asset_id 升序，便于并列稳定排序）。"""

    def __init__(self, ids: Sequence[str], matrix: FloatArray) -> None:
        self.ids = tuple(ids)
        self.matrix = matrix
        self._index = {asset_id: position for position, asset_id in enumerate(self.ids)}

    def __len__(self) -> int:
        return len(self.ids)

    def top_k(
        self,
        query_vector: FloatArray,
        allowed: set[str] | None,
        k: int,
        *,
        positive_only: bool = True,
        excluded: set[str] | None = None,
    ) -> list[tuple[str, float]]:
        """余弦相似度 Top-K；矩阵按 asset_id 排序并用稳定排序保证并列确定。"""
        if not self.ids or self.matrix.size == 0:
            return []
        query = np.asarray(query_vector, dtype=np.float32).reshape(-1)
        if query.shape[0] != self.matrix.shape[1]:
            raise CubbyError("STORAGE_ERROR", "查询向量维度与缓存不一致", hint="执行 /api/vector/reindex 重算向量")
        if allowed is None:
            excluded_indices = (
                {self._index[asset_id] for asset_id in excluded if asset_id in self._index} if excluded else set()
            )
            if excluded_indices:
                selected = [index for index in range(len(self.ids)) if index not in excluded_indices]
            else:
                selected = list(range(len(self.ids)))
        else:
            selected = [self._index[asset_id] for asset_id in self.ids if asset_id in allowed]
        if not selected:
            return []
        if len(selected) == len(self.ids):
            scores = self.matrix @ query
            ordered_ids = self.ids
        else:
            scores = self.matrix[selected] @ query
            ordered_ids = tuple(self.ids[index] for index in selected)
        order = np.argsort(-scores, kind="stable")
        result: list[tuple[str, float]] = []
        for position in order:
            score = float(scores[int(position)])
            if positive_only and score <= 0.0:
                break
            result.append((ordered_ids[int(position)], score))
            if len(result) >= k:
                break
        return result

    def scores_for(self, query_vector: FloatArray, asset_ids: Iterable[str]) -> dict[str, float]:
        """对指定资产子集在已加载矩阵上补算余弦相似度（不重新编码查询）。"""
        wanted = list(dict.fromkeys(str(asset_id) for asset_id in asset_ids if asset_id in self._index))
        if not wanted or self.matrix.size == 0:
            return {}
        query = np.asarray(query_vector, dtype=np.float32).reshape(-1)
        if query.shape[0] != self.matrix.shape[1]:
            raise CubbyError("STORAGE_ERROR", "查询向量维度与缓存不一致", hint="执行 /api/vector/reindex 重算向量")
        positions = [self._index[asset_id] for asset_id in wanted]
        scores = self.matrix[positions] @ query
        return {asset_id: float(scores[index]) for index, asset_id in enumerate(wanted)}


class VectorCache:
    """进程内向量缓存：首次需要时从数据库加载，写入/删除后按模态失效。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str, str], LoadedVectors] = {}
        self._generation = 0

    def load(self, conn: sqlite3.Connection, modality: str, model: str, *, view: str = "full") -> LoadedVectors:
        key = (modality, model, view)
        with self._lock:
            cached = self._entries.get(key)
            generation = self._generation
        if cached is not None:
            return cached
        if view == "full":
            stored = load_model_vectors(conn, modality, model)
        else:
            stored = load_model_vectors(conn, modality, model, view=view)
        ids: list[str] = []
        rows: list[FloatArray] = []
        for item in stored:
            expected_bytes = item.dim * 4
            if item.dim <= 0 or len(item.blob) != expected_bytes:
                raise CubbyError("STORAGE_ERROR", "向量缓存数据损坏", hint="执行 /api/vector/reindex 重算向量")
            vector = np.frombuffer(item.blob, dtype="<f4").astype(np.float32)
            if not bool(np.all(np.isfinite(vector))):
                raise CubbyError("STORAGE_ERROR", "向量缓存包含非法数值", hint="执行 /api/vector/reindex 重算向量")
            ids.append(item.asset_id)
            rows.append(vector)
        try:
            matrix = np.vstack(rows).astype(np.float32, copy=False) if rows else np.zeros((0, 0), dtype=np.float32)
        except ValueError as exc:
            raise CubbyError("STORAGE_ERROR", "向量缓存维度不一致", hint="执行 /api/vector/reindex 重算向量") from exc
        loaded = LoadedVectors(ids, matrix)
        with self._lock:
            if self._generation == generation:
                self._entries[key] = loaded
        return loaded

    def invalidate(self, modality: str | None = None) -> None:
        with self._lock:
            self._generation += 1
            if modality is None:
                self._entries.clear()
                return
            for key in [item for item in self._entries if item[0] == modality]:
                del self._entries[key]
