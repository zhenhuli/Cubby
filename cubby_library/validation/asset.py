"""资产字段严格校验与规范化（创建 / 更新 patch，docs/03 §2、§7）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from cubby_library.validation.common import field_error, raise_invalid
from cubby_library.validation.limits import ValidationLimits
from cubby_library.validation.normalize import (
    normalize_attributes,
    normalize_keywords,
    normalize_tags,
    normalize_text,
    sanitize_source_filename,
)
from cubby_library.validation.schemas import validate_schema

WRITABLE_FIELDS = (
    "category",
    "caption",
    "description",
    "tags",
    "extra_keywords",
    "attributes",
    "transcript",
    "batch_id",
    "preview_key",
    "proxy_key",
)
IMMUTABLE_FIELDS = (
    "asset_id",
    "asset_key",
    "file_hash",
    "media_type",
    "technical",
    "owner",
    "status",
    "revision",
    "created_at",
    "updated_at",
    "archived_at",
)
MAX_EXTRA_KEYWORDS = 20
MAX_TRANSCRIPT_CHARS = 20000
MAX_BATCH_ID_CHARS = 64


def _string_items(raw: object) -> list[str]:
    if isinstance(raw, list):
        return [str(item) for item in raw]
    return []


def _normalize_optional_key(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    text = normalize_text(raw)
    return text or None


def _check_length(errors: list[dict[str, str]], field: str, value: str, min_len: int, max_len: int) -> None:
    if len(value) < min_len:
        errors.append(field_error(field, "min_length", f"{field} 至少 {min_len} 字", "补充内容后重试"))
    if len(value) > max_len:
        errors.append(field_error(field, "max_length", f"{field} 最多 {max_len} 字", "精简内容后重试"))


def _check_tags(errors: list[dict[str, str]], tags: list[str], limits: ValidationLimits) -> None:
    if not tags:
        errors.append(field_error("tags", "min_items", "tags 至少 1 个", "补充分类标签"))
    if len(tags) > limits.max_tags:
        errors.append(field_error("tags", "max_items", f"tags 最多 {limits.max_tags} 个", "移除多余标签"))
    for tag in tags:
        if len(tag) > limits.tag_max_len:
            errors.append(field_error("tags", "max_length", f"单个标签最多 {limits.tag_max_len} 字", "缩短标签"))
            break


def _check_keywords(errors: list[dict[str, str]], keywords: list[str], limits: ValidationLimits) -> None:
    if len(keywords) > MAX_EXTRA_KEYWORDS:
        errors.append(field_error("extra_keywords", "max_items", "extra_keywords 最多 20 个", "移除多余关键词"))
    for keyword in keywords:
        if len(keyword) > limits.tag_max_len:
            errors.append(
                field_error("extra_keywords", "max_length", f"单个关键词最多 {limits.tag_max_len} 字", "缩短关键词")
            )
            break


def _check_transcript(errors: list[dict[str, str]], media_type: str, category: str, transcript: str) -> None:
    if media_type == "image" and transcript:
        errors.append(field_error("transcript", "invalid", "图片的 transcript 必须为空", "移除 transcript"))
    if len(transcript) > MAX_TRANSCRIPT_CHARS:
        errors.append(field_error("transcript", "max_length", "transcript 最多 20000 字", "精简逐字稿"))
    if media_type == "audio" and category == "voice" and not transcript:
        errors.append(field_error("transcript", "required", "voice 音频必须提供 transcript", "补充逐字稿"))


def _duration_has_valid_precision(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    exponent = Decimal(str(value)).as_tuple().exponent
    return isinstance(exponent, int) and exponent >= -2


def _check_technical(errors: list[dict[str, str]], media_type: str, raw: object) -> dict[str, Any]:
    if media_type == "image":
        return {}
    technical = raw if isinstance(raw, dict) else {}
    duration = technical.get("duration")
    if not _duration_has_valid_precision(duration):
        errors.append(
            field_error("technical.duration", "range", "duration 必须为正数且最多 2 位小数", "传秒数，如 12.5")
        )
    if media_type == "video":
        return {"duration": duration, "width": technical.get("width"), "height": technical.get("height")}
    return {"duration": duration}


def _check_text_limits(
    errors: list[dict[str, str]],
    limits: ValidationLimits,
    *,
    media_type: str,
    category: str,
    caption: str,
    description: str,
    tags: list[str],
    keywords: list[str],
    attributes: Mapping[str, object],
    transcript: str,
    batch_id: str,
) -> None:
    _check_length(errors, "caption", caption, limits.caption_min, limits.caption_max)
    _check_length(errors, "description", description, limits.description_min, limits.description_max)
    _check_tags(errors, tags, limits)
    _check_keywords(errors, keywords, limits)
    _check_transcript(errors, media_type, category, transcript)
    if len(attributes) > limits.max_attributes:
        errors.append(
            field_error("attributes", "max_properties", f"attributes 最多 {limits.max_attributes} 键", "移除多余属性")
        )
    if len(batch_id) > MAX_BATCH_ID_CHARS:
        errors.append(field_error("batch_id", "max_length", "batch_id 最多 64 字", "缩短批次标识"))


def _normalize_source_filename(payload: Mapping[str, Any]) -> str:
    raw = payload.get("source_filename")
    return sanitize_source_filename(raw) if isinstance(raw, str) and raw.strip() else ""


def _normalize_create_fields(
    payload: Mapping[str, Any], limits: ValidationLimits
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    media_type = str(payload["media_type"])
    category = normalize_text(str(payload.get("category") or ""))
    if media_type == "video" and not category:
        category = "clip"
    caption = normalize_text(str(payload["caption"]))
    description = normalize_text(str(payload["description"]), multiline=True)
    tags = normalize_tags(_string_items(payload.get("tags")))
    extra_keywords = normalize_keywords(_string_items(payload.get("extra_keywords")), tags)
    raw_attributes = payload.get("attributes", {})
    attributes, attr_errors = normalize_attributes(raw_attributes if isinstance(raw_attributes, dict) else {})
    transcript = normalize_text(str(payload.get("transcript") or ""), multiline=True)
    batch_id = normalize_text(str(payload.get("batch_id") or ""))
    preview_key = _normalize_optional_key(payload.get("preview_key"))
    proxy_key = _normalize_optional_key(payload.get("proxy_key"))
    errors: list[dict[str, str]] = list(attr_errors)
    _check_text_limits(
        errors,
        limits,
        media_type=media_type,
        category=category,
        caption=caption,
        description=description,
        tags=tags,
        keywords=extra_keywords,
        attributes=attributes,
        transcript=transcript,
        batch_id=batch_id,
    )
    technical = _check_technical(errors, media_type, payload.get("technical"))
    source_filename = _normalize_source_filename(payload)
    normalized: dict[str, Any] = {
        "asset_key": str(payload["asset_key"]),
        "media_type": media_type,
        "category": category,
        "caption": caption,
        "description": description,
        "tags": tags,
        "extra_keywords": extra_keywords,
        "attributes": attributes,
        "transcript": transcript,
        "technical": technical,
        "preview_key": preview_key,
        "proxy_key": proxy_key,
        "batch_id": batch_id,
    }
    normalized.update({"source_filename": source_filename} if source_filename else {})
    return normalized, errors


def validate_asset_create(
    payload: Mapping[str, Any],
    limits: ValidationLimits | None = None,
    *,
    schema_dir: str | None = None,
) -> dict[str, Any]:
    """校验并规范化 create_asset 入参；失败抛 INVALID_ARGUMENT。"""
    effective_limits = limits or ValidationLimits()
    validate_schema("asset_create.json", payload, schema_dir=schema_dir)
    normalized, errors = _normalize_create_fields(payload, effective_limits)
    if errors:
        raise_invalid(errors)
    file_hash = payload.get("file_hash")
    if isinstance(file_hash, str) and file_hash:
        normalized["file_hash"] = file_hash
    return normalized


def _check_patch_keys(patch: Mapping[str, Any]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    for key in patch:
        if key in IMMUTABLE_FIELDS:
            errors.append(field_error(key, "immutable_field", f"字段不可修改：{key}", "移除该字段"))
        elif key not in WRITABLE_FIELDS and key != "if_revision":
            errors.append(field_error(key, "unknown_field", f"未知字段：{key}", "移除该字段或查看 get_contract"))
    return errors


def _apply_patch_text(
    payload: Mapping[str, Any],
    limits: ValidationLimits,
    normalized: dict[str, Any],
    errors: list[dict[str, str]],
) -> None:
    if "category" in payload:
        normalized["category"] = normalize_text(str(payload["category"]))
    if "caption" in payload:
        caption = normalize_text(str(payload["caption"]))
        _check_length(errors, "caption", caption, limits.caption_min, limits.caption_max)
        normalized["caption"] = caption
    if "description" in payload:
        description = normalize_text(str(payload["description"]), multiline=True)
        _check_length(errors, "description", description, limits.description_min, limits.description_max)
        normalized["description"] = description


def _apply_patch_tail_fields(
    payload: Mapping[str, Any],
    limits: ValidationLimits,
    normalized: dict[str, Any],
    errors: list[dict[str, str]],
    existing_tags: Sequence[str],
) -> None:
    if "tags" in payload:
        tags = normalize_tags(_string_items(payload.get("tags")))
        _check_tags(errors, tags, limits)
        normalized["tags"] = tags
    if "extra_keywords" in payload:
        keywords = _string_items(payload.get("extra_keywords"))
        known_tags = normalized["tags"] if "tags" in normalized else normalize_tags(existing_tags)
        filtered = normalize_keywords(keywords, known_tags)
        _check_keywords(errors, filtered, limits)
        normalized["extra_keywords"] = filtered
    if "transcript" in payload:
        transcript = normalize_text(str(payload.get("transcript") or ""), multiline=True)
        if len(transcript) > MAX_TRANSCRIPT_CHARS:
            errors.append(field_error("transcript", "max_length", "transcript 最多 20000 字", "精简逐字稿"))
        normalized["transcript"] = transcript
    if "batch_id" in payload:
        batch_id = normalize_text(str(payload.get("batch_id") or ""))
        if len(batch_id) > MAX_BATCH_ID_CHARS:
            errors.append(field_error("batch_id", "max_length", "batch_id 最多 64 字", "缩短批次标识"))
        normalized["batch_id"] = batch_id


def _apply_patch_attributes(
    payload: Mapping[str, Any],
    limits: ValidationLimits,
    normalized: dict[str, Any],
    errors: list[dict[str, str]],
) -> None:
    if "attributes" not in payload:
        return
    raw_attributes = payload.get("attributes", {})
    attributes, attr_errors = normalize_attributes(raw_attributes if isinstance(raw_attributes, dict) else {})
    errors.extend(attr_errors)
    if len(attributes) > limits.max_attributes:
        errors.append(
            field_error("attributes", "max_properties", f"attributes 最多 {limits.max_attributes} 键", "移除多余属性")
        )
    normalized["attributes"] = attributes


def _normalize_patch_values(
    payload: Mapping[str, Any],
    limits: ValidationLimits,
    existing_tags: Sequence[str],
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    normalized: dict[str, Any] = {}
    errors: list[dict[str, str]] = []
    _apply_patch_text(payload, limits, normalized, errors)
    _apply_patch_tail_fields(payload, limits, normalized, errors, existing_tags)
    _apply_patch_attributes(payload, limits, normalized, errors)
    for key in ("preview_key", "proxy_key"):
        if key in payload:
            normalized[key] = _normalize_optional_key(payload.get(key))
    if "if_revision" in payload:
        normalized["if_revision"] = payload["if_revision"]
    return normalized, errors


def validate_asset_patch(
    payload: Mapping[str, Any],
    limits: ValidationLimits | None = None,
    *,
    schema_dir: str | None = None,
    existing_tags: Sequence[str] = (),
) -> dict[str, Any]:
    """校验并规范化 update_asset 的 patch；拒绝未知与不可变字段。"""
    effective_limits = limits or ValidationLimits()
    errors = _check_patch_keys(payload)
    if errors:
        raise_invalid(errors)
    validate_schema("asset_update.json", payload, schema_dir=schema_dir)
    normalized, errors = _normalize_patch_values(payload, effective_limits, existing_tags)
    if errors:
        raise_invalid(errors)
    return normalized
