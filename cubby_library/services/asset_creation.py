"""新建资产：technical 字段构建与主表行构造（docs/03 §2.1、§7.1）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from cubby_library.services.asset_helpers import generate_asset_id
from cubby_library.services.media import image_dimensions
from cubby_library.services.visual_duplicates import image_data_with_hash, object_visual_hash
from cubby_library.storage.assets import AssetRow, get_asset_row
from cubby_library.storage.db import utc_now_iso
from cubby_library.storage.objects import ObjectStore


def build_technical(
    objects: ObjectStore,
    normalized: Mapping[str, Any],
    mime: str,
    size_bytes: int,
    asset_key: str,
    *,
    image_data: bytes | None = None,
) -> dict[str, Any]:
    media_type = str(normalized["media_type"])
    source = normalized.get("source_filename") or Path(asset_key).name
    technical: dict[str, Any] = {
        "mime": mime,
        "size_bytes": size_bytes,
        "source_filename": str(source),
    }
    if media_type == "image":
        data = image_data if image_data is not None else objects.read_bytes(asset_key)
        width, height = image_dimensions(data, mime)
        technical["width"] = width
        technical["height"] = height
    elif media_type == "video":
        supplied = dict(cast(Mapping[str, Any], normalized["technical"]))
        technical.update({"duration": supplied["duration"], "width": supplied["width"], "height": supplied["height"]})
    else:
        supplied = dict(cast(Mapping[str, Any], normalized["technical"]))
        technical["duration"] = supplied["duration"]
    return technical


def new_asset_row(
    conn: sqlite3.Connection,
    *,
    actor: str,
    objects: ObjectStore,
    normalized: Mapping[str, Any],
    mime: str,
    size_bytes: int,
    file_hash: str,
) -> tuple[AssetRow, str | None, str | None]:
    """构造资产行并计算图片/视频封面的感知哈希（返回行、哈希、哈希来源 key）。"""
    asset_id = generate_asset_id()
    while get_asset_row(conn, asset_id) is not None:
        asset_id = generate_asset_id()
    stamp = utc_now_iso()
    media_type = str(normalized["media_type"])
    asset_key = str(normalized["asset_key"])
    image_data: bytes | None = None
    visual_hash: str | None = None
    visual_source: str | None = None
    if media_type == "image":
        image_data, visual_hash = image_data_with_hash(objects, asset_key)
        visual_source = asset_key
    elif media_type == "video":
        visual_source = cast(str, normalized["preview_key"])
        visual_hash = object_visual_hash(objects, visual_source)
    technical = build_technical(objects, normalized, mime, size_bytes, asset_key, image_data=image_data)
    row = AssetRow(
        asset_id=asset_id,
        asset_key=asset_key,
        file_hash=file_hash,
        media_type=media_type,
        category=str(normalized["category"]),
        caption=str(normalized["caption"]),
        description=str(normalized["description"]),
        extra_keywords=list(cast(list[str], normalized["extra_keywords"])),
        attributes=dict(cast(dict[str, Any], normalized["attributes"])),
        transcript=str(normalized["transcript"]),
        technical=technical,
        preview_key=cast(str | None, normalized["preview_key"]),
        proxy_key=cast(str | None, normalized["proxy_key"]),
        status="active",
        revision=1,
        owner=actor,
        batch_id=str(normalized["batch_id"]),
        created_at=stamp,
        updated_at=stamp,
        archived_at=None,
    )
    return row, visual_hash, visual_source
