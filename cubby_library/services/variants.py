"""资产下载/媒体变体解析（original / preview / proxy）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cubby_library.errors import CubbyError
from cubby_library.storage.assets import AssetRow
from cubby_library.storage.object_keys import mime_for_object_key


@dataclass(frozen=True)
class ResolvedVariant:
    purpose: str
    object_key: str
    mime: str
    suggested_filename: str


def _missing_variant(asset_id: str, variant: str) -> CubbyError:
    return CubbyError(
        "NOT_FOUND",
        f"资产没有 {variant} 对象",
        hint=f"该资产未上传 variant={variant} 的文件",
        details={"asset_id": asset_id, "variant": variant},
    )


def resolve_variant(row: AssetRow, variant: str) -> ResolvedVariant:
    """按资产记录与变体名解析对象 key、mime 与建议保存名。"""
    if variant == "original":
        raw_mime = row.technical.get("mime")
        mime = str(raw_mime) if isinstance(raw_mime, str) and raw_mime else mime_for_object_key(row.asset_key)
        source = row.technical.get("source_filename")
        suggested = source if isinstance(source, str) and source else Path(row.asset_key).name
        return ResolvedVariant(purpose="asset", object_key=row.asset_key, mime=mime, suggested_filename=suggested)
    if variant == "preview":
        if not row.preview_key:
            raise _missing_variant(row.asset_id, "preview")
        mime = mime_for_object_key(row.preview_key)
        return ResolvedVariant(
            purpose="preview",
            object_key=row.preview_key,
            mime=mime,
            suggested_filename=Path(row.preview_key).name,
        )
    if variant == "proxy":
        if not row.proxy_key:
            raise _missing_variant(row.asset_id, "proxy")
        mime = mime_for_object_key(row.proxy_key)
        return ResolvedVariant(
            purpose="proxy",
            object_key=row.proxy_key,
            mime=mime,
            suggested_filename=Path(row.proxy_key).name,
        )
    raise CubbyError("INVALID_ARGUMENT", "variant 只能是 original/preview/proxy", details={"field": "variant"})
