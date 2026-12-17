"""按媒体类型拼装文本向量输入与哈希（docs/05 §1，常量单一来源）。"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any

TOTAL_MAX_CHARS = 500

FIELD_QUOTAS: dict[str, int] = {
    "caption": 120,
    "tags": 100,
    "extra_keywords": 60,
    "description": 220,
    "transcript": 120,
    "attributes": 60,
    "category": 20,
}

VOICE_DESCRIPTION_QUOTA = 180
VOICE_TRANSCRIPT_QUOTA = 220

IMAGE_ORDER: tuple[str, ...] = ("caption", "tags", "extra_keywords", "description", "attributes")
VIDEO_ORDER: tuple[str, ...] = (
    "caption",
    "tags",
    "extra_keywords",
    "description",
    "transcript",
    "attributes",
    "category",
)
AUDIO_ORDER: tuple[str, ...] = ("caption", "tags", "extra_keywords", "description", "attributes", "category")
VOICE_ORDER: tuple[str, ...] = (
    "caption",
    "transcript",
    "description",
    "tags",
    "extra_keywords",
    "attributes",
    "category",
)

CATEGORY_WORDS: dict[str, str] = {
    "clip": "视频片段",
    "raw": "原始素材",
    "bgm": "背景音乐",
    "voice": "语音",
    "sfx": "音效",
}


def _clean(value: object) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _text_field(field: str, values: Mapping[str, Any], tags: Sequence[str]) -> str:
    if field == "tags":
        return " ".join(_clean(tag) for tag in tags if _clean(tag))
    if field == "extra_keywords":
        raw = values.get("extra_keywords")
        if not isinstance(raw, (list, tuple)):
            return ""
        return " ".join(_clean(item) for item in raw if _clean(item))
    if field == "attributes":
        raw = values.get("attributes")
        if not isinstance(raw, Mapping):
            return ""
        parts: list[str] = []
        for key in sorted(str(item) for item in raw):
            value = raw.get(key)
            if value is None:
                continue
            cleaned = _clean(value)
            if cleaned:
                parts.append(f"{key}：{cleaned}")
        return "；".join(parts)
    if field == "category":
        category = _clean(values.get("category"))
        return CATEGORY_WORDS.get(category, category)
    value = values.get(field)
    return _clean(value) if isinstance(value, str) else ""


def _order_for(media_type: str, category: str) -> tuple[str, ...]:
    if media_type == "image":
        return IMAGE_ORDER
    if media_type == "video":
        return VIDEO_ORDER
    if category == "voice":
        return VOICE_ORDER
    return AUDIO_ORDER


def _quota_for(field: str, category: str) -> int:
    if category == "voice":
        if field == "description":
            return VOICE_DESCRIPTION_QUOTA
        if field == "transcript":
            return VOICE_TRANSCRIPT_QUOTA
    return FIELD_QUOTAS[field]


def compose_text(values: Mapping[str, Any], tags: Sequence[str]) -> str:
    """按媒体/分类顺序拼装文本，字段配额与总长受控（换行连接）。"""
    media_type = _clean(values.get("media_type"))
    category = _clean(values.get("category"))
    order = _order_for(media_type, category)
    parts: list[str] = []
    used = 0
    for field in order:
        segment = _text_field(field, values, tags)[: _quota_for(field, category)]
        if not segment:
            continue
        separator = 1 if parts else 0
        remaining = TOTAL_MAX_CHARS - used - separator
        if remaining <= 0:
            break
        if len(segment) > remaining:
            segment = segment[:remaining]
        parts.append(segment)
        used += separator + len(segment)
    return "\n".join(parts)


def text_hash(model_name: str, composed_text: str) -> str:
    """文本向量缓存键：模型名 + 拼装文本。"""
    return hashlib.sha256(f"{model_name}\n{composed_text}".encode()).hexdigest()


def image_source_key(media_type: str, asset_key: str, preview_key: str | None) -> str | None:
    """图片用原图、视频用封面，音频无图像向量。"""
    if media_type == "image":
        return asset_key
    if media_type == "video":
        return preview_key
    return None


def image_source_hash(model_name: str, source_key: str) -> str:
    """图像向量来源键哈希，用于判断封面/原图是否变化。"""
    return hashlib.sha256(f"{model_name}\n{source_key}".encode()).hexdigest()
