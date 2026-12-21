"""感知哈希近重复检测：入库/更新时的哈希写入与相似候选查询（docs/03 §7.1、docs/04 §4）。"""

from __future__ import annotations

import sqlite3
from typing import Any

from cubby_library.errors import CubbyError
from cubby_library.storage.assets import AssetRow
from cubby_library.storage.objects import ObjectStore
from cubby_library.storage.visual_hashes import (
    VisualHashCandidate,
    get_visual_hash,
    list_visual_hash_candidates,
    upsert_visual_hash,
)
from cubby_library.visual_hash import (
    NEAR_DUPLICATE_MAX_DISTANCE,
    VISUAL_HASH_ALGORITHM,
    compute_visual_hash,
    hamming_distance,
    similarity_score,
)

NEAR_DUPLICATE_LIMIT = 5


def image_data_with_hash(objects: ObjectStore, asset_key: str) -> tuple[bytes, str | None]:
    """读取图片对象一次，同时返回字节与感知哈希（供图片解码/尺寸校验复用）。"""
    data = objects.read_bytes(asset_key)
    return data, compute_visual_hash(data)


def object_visual_hash(objects: ObjectStore, object_key: str) -> str | None:
    """读取图片对象并计算感知哈希；读取失败按无哈希处理，不阻断入库。"""
    try:
        return compute_visual_hash(objects.read_bytes(object_key))
    except CubbyError:
        return None


def save_visual_hash(
    conn: sqlite3.Connection,
    *,
    asset_id: str,
    hash_value: str | None,
    source_key: str,
    updated_at: str | None = None,
) -> None:
    """写入感知哈希；hash_value 为空时保存空串，表示已计算但不可用，避免重复计算。"""
    upsert_visual_hash(
        conn,
        asset_id=asset_id,
        algorithm=VISUAL_HASH_ALGORITHM,
        hash_value=hash_value or "",
        source_key=source_key,
        updated_at=updated_at,
    )


def refresh_video_visual_hash(conn: sqlite3.Connection, objects: ObjectStore, row: AssetRow) -> None:
    """视频换封面后刷新感知哈希；封面读取/解码失败时记录空哈希。"""
    if not row.preview_key:
        return
    save_visual_hash(
        conn,
        asset_id=row.asset_id,
        hash_value=object_visual_hash(objects, row.preview_key),
        source_key=row.preview_key,
        updated_at=row.updated_at,
    )


def _near_duplicate_payload(candidate: VisualHashCandidate, distance: int) -> dict[str, Any]:
    return {
        "asset_id": candidate.asset_id,
        "caption": candidate.caption,
        "media_type": candidate.media_type,
        "status": candidate.status,
        "distance": distance,
        "similarity": similarity_score(distance),
    }


def find_matches(
    conn: sqlite3.Connection,
    *,
    media_type: str,
    hash_value: str | None,
    exclude_asset_id: str | None = None,
) -> list[dict[str, Any]]:
    """在同媒体类型内按汉明距离阈值查找近重复，按距离升序返回最多 5 条。"""
    if not hash_value:
        return []
    candidates = list_visual_hash_candidates(
        conn,
        media_type=media_type,
        algorithm=VISUAL_HASH_ALGORITHM,
        exclude_asset_id=exclude_asset_id,
    )
    matches: list[tuple[int, VisualHashCandidate]] = []
    for candidate in candidates:
        try:
            distance = hamming_distance(hash_value, candidate.hash)
        except ValueError:
            continue
        if distance <= NEAR_DUPLICATE_MAX_DISTANCE:
            matches.append((distance, candidate))
    matches.sort(key=lambda item: (item[0], item[1].asset_id))
    return [_near_duplicate_payload(candidate, distance) for distance, candidate in matches[:NEAR_DUPLICATE_LIMIT]]


def find_asset_near_duplicates(
    conn: sqlite3.Connection,
    *,
    objects: ObjectStore,
    row: AssetRow,
) -> list[dict[str, Any]]:
    """按已存哈希查相似资产；存量资产缺哈希时按需现算，但不写库。"""
    hash_value = get_visual_hash(conn, row.asset_id, VISUAL_HASH_ALGORITHM)
    if hash_value is None and row.media_type in {"image", "video"}:
        source_key = row.asset_key if row.media_type == "image" else row.preview_key
        if source_key and objects.exists(source_key):
            try:
                hash_value = compute_visual_hash(objects.read_bytes(source_key))
            except CubbyError:
                hash_value = None
    return find_matches(
        conn,
        media_type=row.media_type,
        hash_value=hash_value,
        exclude_asset_id=row.asset_id,
    )
