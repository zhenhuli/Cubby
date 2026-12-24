"""文本多视图拼装与缓存哈希（docs/05 §1，D-100）：常量单一来源、纯函数。

边界：只对已有文本元数据做视图切分，不调用大模型、不抽视频帧、不做声学向量；
full 视图沿用 compose_text 与 text_hash 原公式以保证升级后存量主视图向量可直接复用。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from cubby_library.embedding.compose import CATEGORY_WORDS, compose_text, text_hash
from cubby_library.storage.token_index import attributes_search_text

TEXT_EXTRA_VIEWS: tuple[str, ...] = ("summary", "keyword", "detail:0", "detail:1")
TEXT_VIEWS: tuple[str, ...] = ("full", *TEXT_EXTRA_VIEWS)

SUMMARY_MAX_CHARS = 160
KEYWORD_MAX_CHARS = 220
DETAIL_WINDOW_CHARS = 480
DETAIL_MIN_CHARS = 20
DETAIL_FIRST_SEGMENT_SKIP_CHARS = 160

_SUMMARY_CAPTION_QUOTA = 120
_SUMMARY_TAGS_QUOTA = 60
_KEYWORD_TAGS_QUOTA = 80
_KEYWORD_EXTRA_QUOTA = 80
_KEYWORD_ATTR_QUOTA = 60


def _clean(value: object) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _list_words(values: Mapping[str, Any], key: str) -> str:
    raw = values.get(key)
    if not isinstance(raw, (list, tuple)):
        return ""
    return " ".join(cleaned for item in raw if (cleaned := _clean(item)))


def _join_quota(segments: Sequence[str], max_chars: int) -> str:
    parts: list[str] = []
    used = 0
    for segment in segments:
        if not segment:
            continue
        separator = 1 if parts else 0
        remaining = max_chars - used - separator
        if remaining <= 0:
            break
        piece = segment[:remaining]
        parts.append(piece)
        used += separator + len(piece)
    return "\n".join(parts)


def _summary_text(values: Mapping[str, Any], tags: Sequence[str]) -> str:
    category = _clean(values.get("category"))
    category_word = CATEGORY_WORDS.get(category, category) if category else ""
    tags_joined = " ".join(_clean(tag) for tag in tags if _clean(tag))
    segments = [
        _clean(values.get("caption"))[:_SUMMARY_CAPTION_QUOTA],
        tags_joined[:_SUMMARY_TAGS_QUOTA],
        category_word,
    ]
    return _join_quota(segments, SUMMARY_MAX_CHARS)


def _keyword_text(values: Mapping[str, Any], tags: Sequence[str]) -> str:
    tags_joined = " ".join(_clean(tag) for tag in tags if _clean(tag))
    attrs = values.get("attributes")
    attr_text = attributes_search_text(attrs) if isinstance(attrs, Mapping) else ""
    segments = [
        tags_joined[:_KEYWORD_TAGS_QUOTA],
        _list_words(values, "extra_keywords")[:_KEYWORD_EXTRA_QUOTA],
        attr_text[:_KEYWORD_ATTR_QUOTA],
    ]
    return _join_quota(segments, KEYWORD_MAX_CHARS)


def _description_rest(description: object) -> str:
    """剥离首段检索摘要：多非空行取第 2 行起，单非空行跳过前 min(len,160) 字。"""
    lines = [cleaned for raw in str(description or "").splitlines() if (cleaned := _clean(raw))]
    if not lines:
        return ""
    if len(lines) >= 2:
        return " ".join(lines[1:]).strip()
    first = lines[0]
    return first[min(len(first), DETAIL_FIRST_SEGMENT_SKIP_CHARS) :].strip()


def compose_view_texts(values: Mapping[str, Any], tags: Sequence[str]) -> dict[str, str]:
    """按 TEXT_VIEWS 固定顺序返回应存在的非空视图文本（full 恒排第一，其余空/短尾跳过）。"""
    result: dict[str, str] = {}
    full = compose_text(values, tags)
    if full:
        result["full"] = full
    summary = _summary_text(values, tags)
    if summary:
        result["summary"] = summary
    keyword = _keyword_text(values, tags)
    if keyword:
        result["keyword"] = keyword
    rest = _description_rest(values.get("description"))
    for index in range(2):
        start = index * DETAIL_WINDOW_CHARS
        piece = rest[start : start + DETAIL_WINDOW_CHARS].strip()
        if len(piece) >= DETAIL_MIN_CHARS:
            result[f"detail:{index}"] = piece
    return result


def view_text_hash(hash_key: str, view: str, view_text: str) -> str:
    """full 保持历史哈希公式不变；非 full 视图使用 hash_key@view 做域隔离。"""
    if view == "full":
        return text_hash(hash_key, view_text)
    return text_hash(f"{hash_key}@{view}", view_text)


def expected_text_views(values: Mapping[str, Any], tags: Sequence[str], hash_key: str) -> dict[str, tuple[str, str]]:
    """返回期望的 {view: (text, digest)}，供 worker 增量比对与写入使用。"""
    return {
        view: (text, view_text_hash(hash_key, view, text)) for view, text in compose_view_texts(values, tags).items()
    }
