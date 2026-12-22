"""资产响应形状、标识生成与审计摘要等纯函数（docs/03 §2、§7，docs/06 §4）。"""

from __future__ import annotations

import secrets
from typing import Any

from cubby_library.services.asset_quality import quality_warnings
from cubby_library.storage.assets import AssetRow

_SUMMARY_TEXT_LIMIT = 40


def generate_asset_id() -> str:
    """生成 `as_` + 12 位小写十六进制资产 ID。"""
    return f"as_{secrets.token_hex(6)}"


def asset_to_dict(row: AssetRow, tags: list[str], vector_status: dict[str, str]) -> dict[str, Any]:
    """把 AssetRow 转为 asset.json 契约对象（含派生 vector_status）。"""
    return {
        "asset_id": row.asset_id,
        "asset_key": row.asset_key,
        "file_hash": row.file_hash,
        "media_type": row.media_type,
        "category": row.category,
        "caption": row.caption,
        "description": row.description,
        "tags": list(tags),
        "extra_keywords": list(row.extra_keywords),
        "attributes": dict(row.attributes),
        "transcript": row.transcript,
        "technical": dict(row.technical),
        "preview_key": row.preview_key,
        "proxy_key": row.proxy_key,
        "owner": row.owner,
        "batch_id": row.batch_id,
        "status": row.status,
        "revision": row.revision,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "archived_at": row.archived_at,
        "vector_status": dict(vector_status),
    }


def field_summary(value: object) -> object:
    """生成审计用旧值摘要：长文本截断、列表/对象只保留规模信息。"""
    if isinstance(value, str):
        if len(value) <= _SUMMARY_TEXT_LIMIT:
            return value
        return f"{value[:_SUMMARY_TEXT_LIMIT]}…（共 {len(value)} 字）"
    if isinstance(value, list):
        return {"count": len(value)}
    if isinstance(value, dict):
        return {"keys": sorted(str(key) for key in value)[:10]}
    return value


def update_audit_detail(changes: dict[str, object]) -> dict[str, Any]:
    """构造 asset.update 审计 detail：仅记录变更字段名与旧值摘要。"""
    return {"changes": {field: {"old": field_summary(old)} for field, old in changes.items()}}


def duplicate_response(
    asset: dict[str, Any], *, notes: list[str], near_duplicates: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """重复入库统一响应：返回既有资产且标记 duplicate/idempotent。"""
    return {
        "asset": asset,
        "duplicate": True,
        "idempotent": True,
        "notes": notes,
        "near_duplicates": list(near_duplicates or []),
        "vector_status": dict(asset["vector_status"]),
        "quality_warnings": quality_warnings(asset),
    }


def create_response(asset: dict[str, Any], *, near_duplicates: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "asset": asset,
        "duplicate": False,
        "idempotent": False,
        "notes": [],
        "near_duplicates": list(near_duplicates or []),
        "vector_status": dict(asset["vector_status"]),
        "quality_warnings": quality_warnings(asset),
    }
