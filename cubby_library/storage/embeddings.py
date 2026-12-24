"""向量缓存表与失败记录表的 SQL 存取（docs/03 §4、docs/05 §4，D-100 view 列）。"""

from __future__ import annotations

import math
import sqlite3
import struct
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from cubby_library.errors import CubbyError
from cubby_library.storage.db import utc_now_iso


@dataclass(frozen=True)
class StoredVector:
    asset_id: str
    modality: str
    model: str
    dim: int
    blob: bytes
    text_hash: str
    updated_at: str
    view: str = "full"


@dataclass(frozen=True)
class VectorPresence:
    """某组模型下已就绪/失败的资产集合，用于批量派生 vector_status（只统计 view='full' 主向量）。"""

    ready_text: frozenset[str]
    ready_image: frozenset[str]
    failed_text: frozenset[str]
    failed_image: frozenset[str]

    def flags(self, asset_id: str) -> tuple[bool, bool, bool, bool]:
        return (
            asset_id in self.ready_text,
            asset_id in self.ready_image,
            asset_id in self.failed_text,
            asset_id in self.failed_image,
        )


def _storage_error(message: str, hint: str = "检查数据库完整性") -> CubbyError:
    return CubbyError("STORAGE_ERROR", message, hint=hint)


def _pack_vector(vector: Sequence[float]) -> bytes:
    values = [float(item) for item in vector]
    if not values or any(not math.isfinite(item) for item in values):
        raise CubbyError("INVALID_ARGUMENT", "向量数据必须是非空有限数值")
    return struct.pack(f"<{len(values)}f", *values)


def upsert_embedding(
    conn: sqlite3.Connection,
    *,
    asset_id: str,
    modality: str,
    model: str,
    vector: Sequence[float],
    text_hash: str,
    updated_at: str | None = None,
    view: str = "full",
) -> None:
    blob = _pack_vector(vector)
    stamp = updated_at or utc_now_iso()
    try:
        conn.execute(
            "INSERT INTO asset_embeddings(asset_id, modality, model, dim, vec, text_hash, updated_at, view) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(asset_id, modality, model, view) DO UPDATE SET dim=excluded.dim, "
            "vec=excluded.vec, text_hash=excluded.text_hash, updated_at=excluded.updated_at",
            (asset_id, modality, model, len(vector), blob, text_hash, stamp, view),
        )
    except sqlite3.Error as exc:
        raise _storage_error("写入向量缓存失败") from exc


def get_embedding_meta(
    conn: sqlite3.Connection,
    asset_id: str,
    modality: str,
    *,
    model: str | None = None,
    view: str = "full",
) -> tuple[str, int, str, int] | None:
    """返回 (model, dim, text_hash, blob_len) 元信息（默认主视图 full，可指定 model 精确过滤）。"""
    try:
        if model is not None:
            row = conn.execute(
                "SELECT model, dim, text_hash, length(vec) AS blob_len FROM asset_embeddings "
                "WHERE asset_id=? AND modality=? AND model=? AND view=?",
                (asset_id, modality, model, view),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT model, dim, text_hash, length(vec) AS blob_len FROM asset_embeddings "
                "WHERE asset_id=? AND modality=? AND view=? ORDER BY updated_at DESC LIMIT 1",
                (asset_id, modality, view),
            ).fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("读取向量元信息失败") from exc
    if row is None:
        return None
    return str(row["model"]), int(row["dim"]), str(row["text_hash"]), int(row["blob_len"])


def load_embedding_hashes(
    conn: sqlite3.Connection,
    asset_id: str,
    modality: str,
    model: str,
) -> dict[str, tuple[int, int, str]]:
    """返回某资产指定模型已存全部视图的 {view: (dim, blob_len, text_hash)}（不读 vec blob）。"""
    try:
        rows = conn.execute(
            "SELECT view, dim, length(vec) AS blob_len, text_hash FROM asset_embeddings "
            "WHERE asset_id=? AND modality=? AND model=?",
            (asset_id, modality, model),
        ).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取向量哈希元信息失败") from exc
    return {str(row["view"]): (int(row["dim"]), int(row["blob_len"]), str(row["text_hash"])) for row in rows}


def has_other_model_embeddings(
    conn: sqlite3.Connection,
    asset_id: str,
    modality: str,
    model: str,
) -> bool:
    """快速判断该资产此模态下是否还残留其它 model 的向量行。"""
    try:
        row = conn.execute(
            "SELECT 1 FROM asset_embeddings WHERE asset_id=? AND modality=? AND model != ? LIMIT 1",
            (asset_id, modality, model),
        ).fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("检查旧模型向量失败") from exc
    return row is not None


def prune_embeddings(
    conn: sqlite3.Connection,
    asset_id: str,
    modality: str,
    model: str,
    keep_views: Collection[str],
) -> None:
    """删除该资产此模态下非当前 model 的行，以及当前 model 下不在 keep_views 中的废弃视图行。"""
    views = sorted(set(keep_views))
    try:
        conn.execute(
            "DELETE FROM asset_embeddings WHERE asset_id=? AND modality=? AND model != ?",
            (asset_id, modality, model),
        )
        if views:
            placeholders = ",".join("?" for _ in views)
            conn.execute(
                f"DELETE FROM asset_embeddings WHERE asset_id=? AND modality=? AND model=? "
                f"AND view NOT IN ({placeholders})",
                (asset_id, modality, model, *views),
            )
        else:
            conn.execute(
                "DELETE FROM asset_embeddings WHERE asset_id=? AND modality=? AND model=?",
                (asset_id, modality, model),
            )
    except sqlite3.Error as exc:
        raise _storage_error("清理过期向量缓存失败") from exc


def delete_embedding(conn: sqlite3.Connection, asset_id: str, modality: str) -> None:
    """删除某资产指定模态的全部视图向量（用于内容更新失效或清理）。"""
    try:
        conn.execute("DELETE FROM asset_embeddings WHERE asset_id=? AND modality=?", (asset_id, modality))
    except sqlite3.Error as exc:
        raise _storage_error("删除向量缓存失败") from exc


def _row_to_stored(row: sqlite3.Row) -> StoredVector:
    return StoredVector(
        asset_id=str(row["asset_id"]),
        modality=str(row["modality"]),
        model=str(row["model"]),
        dim=int(row["dim"]),
        blob=bytes(row["vec"]),
        text_hash=str(row["text_hash"]),
        updated_at=str(row["updated_at"]),
        view=str(row["view"]),
    )


def load_model_vectors(
    conn: sqlite3.Connection,
    modality: str,
    model: str,
    *,
    view: str = "full",
) -> list[StoredVector]:
    """按 asset_id 升序读取某模态/模型/视图的向量（默认 full 主视图，稳定排序保证并列名次确定）。"""
    try:
        rows = conn.execute(
            "SELECT asset_id, modality, model, dim, vec, text_hash, updated_at, view FROM asset_embeddings "
            "WHERE modality=? AND model=? AND view=? ORDER BY asset_id ASC",
            (modality, model, view),
        ).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取向量缓存失败") from exc
    return [_row_to_stored(row) for row in rows]


def _query_sets(
    conn: sqlite3.Connection,
    sql: str,
    params: tuple[object, ...],
) -> tuple[set[str], set[str]]:
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取向量状态失败") from exc
    text_ids: set[str] = set()
    image_ids: set[str] = set()
    for row in rows:
        asset_id = str(row["asset_id"])
        if str(row["modality"]) == "text":
            text_ids.add(asset_id)
        else:
            image_ids.add(asset_id)
    return text_ids, image_ids


def load_presence(conn: sqlite3.Connection, *, text_model: str, image_model: str) -> VectorPresence:
    """批量读取已就绪与失败集合（只看 view='full' 主向量与当前模型，忽略非 full 视图行）。"""
    ready_sql = (
        "SELECT asset_id, modality FROM asset_embeddings "
        "WHERE view='full' AND ((modality='text' AND model=?) OR (modality='image' AND model=?))"
    )
    failed_sql = (
        "SELECT asset_id, modality FROM vector_failures "
        "WHERE (modality='text' AND model=?) OR (modality='image' AND model=?)"
    )
    ready_text, ready_image = _query_sets(conn, ready_sql, (text_model, image_model))
    failed_text, failed_image = _query_sets(conn, failed_sql, (text_model, image_model))
    return VectorPresence(
        frozenset(ready_text),
        frozenset(ready_image),
        frozenset(failed_text),
        frozenset(failed_image),
    )


def _presence_sqls(ids_clause: str) -> tuple[str, str]:
    ready_sql = (
        f"SELECT asset_id, modality FROM asset_embeddings {ids_clause} AND view='full' AND "
        "((modality='text' AND model=?) OR (modality='image' AND model=?))"
    )
    failed_sql = (
        f"SELECT asset_id, modality FROM vector_failures {ids_clause} AND "
        "((modality='text' AND model=?) OR (modality='image' AND model=?))"
    )
    return ready_sql, failed_sql


def load_presence_for_assets(
    conn: sqlite3.Connection,
    asset_ids: list[str],
    *,
    text_model: str,
    image_model: str,
) -> VectorPresence:
    """只为当前页资产读取向量状态（仅 view='full' 主向量），避免搜索时全表扫描向量表。"""
    ready_text: set[str] = set()
    ready_image: set[str] = set()
    failed_text: set[str] = set()
    failed_image: set[str] = set()
    for start in range(0, len(asset_ids), 400):
        chunk = asset_ids[start : start + 400]
        placeholders = ",".join("?" for _ in chunk)
        ready_sql, failed_sql = _presence_sqls(f"WHERE asset_id IN ({placeholders})")
        params = (*chunk, text_model, image_model)
        rt, ri = _query_sets(conn, ready_sql, params)
        ft, fi = _query_sets(conn, failed_sql, params)
        ready_text.update(rt)
        ready_image.update(ri)
        failed_text.update(ft)
        failed_image.update(fi)
    return VectorPresence(
        frozenset(ready_text),
        frozenset(ready_image),
        frozenset(failed_text),
        frozenset(failed_image),
    )


def load_asset_presence(
    conn: sqlite3.Connection,
    asset_id: str,
    *,
    text_model: str,
    image_model: str,
) -> VectorPresence:
    """读取单个资产的向量状态集合（仅 view='full' 主向量）。"""
    ready_sql, failed_sql = _presence_sqls("WHERE asset_id=?")
    rt, ri = _query_sets(conn, ready_sql, (asset_id, text_model, image_model))
    ft, fi = _query_sets(conn, failed_sql, (asset_id, text_model, image_model))
    return VectorPresence(
        frozenset(rt),
        frozenset(ri),
        frozenset(ft),
        frozenset(fi),
    )


def record_failure(
    conn: sqlite3.Connection,
    *,
    asset_id: str,
    modality: str,
    model: str,
    text_hash: str,
    error: str,
    failed_at: str | None = None,
) -> None:
    stamp = failed_at or utc_now_iso()
    try:
        conn.execute(
            "INSERT INTO vector_failures(asset_id, modality, model, text_hash, error, failed_at) "
            "VALUES(?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(asset_id, modality) DO UPDATE SET model=excluded.model, text_hash=excluded.text_hash, "
            "error=excluded.error, failed_at=excluded.failed_at",
            (asset_id, modality, model, text_hash, error[:500], stamp),
        )
    except sqlite3.Error as exc:
        raise _storage_error("写入向量失败记录失败") from exc


def clear_failure(conn: sqlite3.Connection, asset_id: str, modality: str) -> None:
    try:
        conn.execute("DELETE FROM vector_failures WHERE asset_id=? AND modality=?", (asset_id, modality))
    except sqlite3.Error as exc:
        raise _storage_error("清理向量失败记录失败") from exc


def clear_asset_failures(conn: sqlite3.Connection, asset_id: str) -> None:
    try:
        conn.execute("DELETE FROM vector_failures WHERE asset_id=?", (asset_id,))
    except sqlite3.Error as exc:
        raise _storage_error("清理向量失败记录失败") from exc
