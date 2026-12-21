"""资产感知哈希表的 SQL 存取（docs/03 §4）。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from cubby_library.errors import CubbyError
from cubby_library.storage.db import utc_now_iso

_VISUAL_TYPES = ("image", "video")


@dataclass(frozen=True)
class VisualHashCandidate:
    asset_id: str
    media_type: str
    caption: str
    status: str
    preview_key: str | None
    hash: str


@dataclass(frozen=True)
class VisualHashTarget:
    asset_id: str
    media_type: str
    source_key: str


def _storage_error(message: str) -> CubbyError:
    return CubbyError("STORAGE_ERROR", message, hint="检查数据库完整性")


def upsert_visual_hash(
    conn: sqlite3.Connection,
    *,
    asset_id: str,
    algorithm: str,
    hash_value: str,
    source_key: str,
    updated_at: str | None = None,
) -> None:
    """写入/替换资产的感知哈希；hash_value 为空串表示已计算但不可用。"""
    stamp = updated_at or utc_now_iso()
    try:
        conn.execute(
            "INSERT INTO asset_visual_hashes(asset_id, algorithm, hash, source_key, updated_at) "
            "VALUES(?, ?, ?, ?, ?) ON CONFLICT(asset_id) DO UPDATE SET algorithm=excluded.algorithm, "
            "hash=excluded.hash, source_key=excluded.source_key, updated_at=excluded.updated_at",
            (asset_id, algorithm, hash_value, source_key, stamp),
        )
    except sqlite3.Error as exc:
        raise _storage_error("写入感知哈希失败") from exc


def save_visual_hash_for_existing(
    conn: sqlite3.Connection,
    *,
    asset_id: str,
    algorithm: str,
    hash_value: str,
    source_key: str,
    updated_at: str | None = None,
) -> bool:
    """存量补齐：仅在资产仍存在且当前视觉来源 key 未变化时写入，避免覆盖并发更新。"""
    try:
        row = conn.execute(
            "SELECT media_type, asset_key, preview_key FROM assets WHERE asset_id=?",
            (asset_id,),
        ).fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("读取资产视觉来源失败") from exc
    if row is None:
        return False
    media_type = str(row["media_type"])
    current_source = (
        str(row["asset_key"])
        if media_type == "image"
        else (str(row["preview_key"]) if media_type == "video" and row["preview_key"] is not None else None)
    )
    if current_source != source_key:
        return False
    upsert_visual_hash(
        conn,
        asset_id=asset_id,
        algorithm=algorithm,
        hash_value=hash_value,
        source_key=source_key,
        updated_at=updated_at,
    )
    return True


def get_visual_hash(conn: sqlite3.Connection, asset_id: str, algorithm: str) -> str | None:
    try:
        row = conn.execute(
            "SELECT hash FROM asset_visual_hashes WHERE asset_id=? AND algorithm=? AND hash != ''",
            (asset_id, algorithm),
        ).fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("读取感知哈希失败") from exc
    return str(row["hash"]) if row is not None else None


def list_visual_hash_candidates(
    conn: sqlite3.Connection,
    *,
    media_type: str,
    algorithm: str,
    exclude_asset_id: str | None = None,
) -> list[VisualHashCandidate]:
    """读取同媒体类型、同算法的全部可用感知哈希（含归档资产）。"""
    if media_type not in _VISUAL_TYPES:
        return []
    sql = (
        "SELECT a.asset_id, a.media_type, a.caption, a.status, a.preview_key, h.hash "
        "FROM asset_visual_hashes AS h JOIN assets AS a ON a.asset_id = h.asset_id "
        "WHERE a.media_type = ? AND h.algorithm = ? AND h.hash != '' "
    )
    params: list[object] = [media_type, algorithm]
    if exclude_asset_id is not None:
        sql += "AND a.asset_id != ? "
        params.append(exclude_asset_id)
    try:
        rows = conn.execute(sql + "ORDER BY a.created_at DESC, a.asset_id ASC", params).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取候选感知哈希失败") from exc
    return [
        VisualHashCandidate(
            asset_id=str(row["asset_id"]),
            media_type=str(row["media_type"]),
            caption=str(row["caption"]),
            status=str(row["status"]),
            preview_key=str(row["preview_key"]) if row["preview_key"] is not None else None,
            hash=str(row["hash"]),
        )
        for row in rows
    ]


def list_missing_visual_hashes(
    conn: sqlite3.Connection,
    *,
    algorithm: str,
    limit: int,
) -> list[VisualHashTarget]:
    """列出尚未计算或来源 key 已变化的图片/视频封面；用于存量逐步补齐。"""
    if limit <= 0:
        return []
    source_expr = "CASE a.media_type WHEN 'image' THEN a.asset_key WHEN 'video' THEN a.preview_key ELSE NULL END"
    sql = (
        f"SELECT a.asset_id, a.media_type, {source_expr} AS source_key "
        "FROM assets AS a LEFT JOIN asset_visual_hashes AS h ON h.asset_id = a.asset_id "
        f"WHERE a.media_type IN ('image','video') AND {source_expr} IS NOT NULL AND {source_expr} != '' "
        "AND (h.asset_id IS NULL OR h.algorithm != ? OR h.source_key != " + source_expr + ") "
        "ORDER BY a.created_at ASC, a.asset_id ASC LIMIT ?"
    )
    try:
        rows = conn.execute(sql, (algorithm, limit)).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取待补感知哈希列表失败") from exc
    return [
        VisualHashTarget(
            asset_id=str(row["asset_id"]),
            media_type=str(row["media_type"]),
            source_key=str(row["source_key"]),
        )
        for row in rows
    ]
