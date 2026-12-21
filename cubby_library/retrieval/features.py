"""重排特征计算与加权归一化（docs/05 §3.4，权重见 retrieval/constants.py）。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from cubby_library.retrieval.constants import (
    FRESHNESS_HALF_LIFE_DAYS,
    KEYWORD_WEIGHT,
    RERANK_WEIGHTS,
    TAG_WEIGHT,
)


@dataclass(frozen=True)
class FeatureInput:
    """单个候选计算重排特征所需的全部数据；缺失向量以 None 表示。"""

    media_type: str
    caption: str
    extra_keywords: Sequence[str]
    attributes: Mapping[str, Any]
    transcript: str
    preview_key: str | None
    tags: Sequence[str]
    created_at: str
    query_norm: str
    terms: Sequence[str]
    text_sim: float | None = None
    visual_sim: float | None = None
    bm25_norm: float | None = None
    text_temp_missing: bool = False
    visual_temp_missing: bool = False
    usage_count: int = 0
    max_usage: int = 0
    now: datetime | None = None


def clamp01(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return max(0.0, min(1.0, value))


def _term_matches(value: str, term: str) -> bool:
    return bool(value) and (value == term or term in value or value in term)


def _match_credit(value: str, term: str) -> float:
    """按匹配字符占比给分，避免长自然语言里出现一个短标签就拿满分。"""
    folded_value = value.casefold()
    folded_term = term.casefold()
    if not folded_value or not folded_term:
        return 0.0
    if folded_value == folded_term:
        return 1.0
    if folded_value in folded_term:
        return len(folded_value) / len(folded_term)
    if folded_term in folded_value:
        return len(folded_term) / len(folded_value)
    return 0.0


def tag_coverage(tags: Sequence[str], extra_keywords: Sequence[str], query_norm: str, terms: Sequence[str]) -> float:
    """查询切词命中 tags(1.0) 与 extra_keywords(0.5) 的加权覆盖比例，短词包含按字符占比折算。"""
    del query_norm
    if not terms:
        return 0.0
    total = 0.0
    for term in terms:
        tag_credit = max((_match_credit(tag, term) for tag in tags if tag), default=0.0)
        if tag_credit > 0.0:
            total += TAG_WEIGHT * tag_credit
            continue
        keyword_credit = max((_match_credit(keyword, term) for keyword in extra_keywords if keyword), default=0.0)
        total += KEYWORD_WEIGHT * keyword_credit
    return clamp01(total / len(terms))


def exact_match_score(
    caption: str,
    extra_keywords: Sequence[str],
    attributes: Mapping[str, Any],
    query_norm: str,
) -> tuple[float, str | None]:
    """返回 (field_exact 分数, 命中字段名)，取最高权重命中。"""
    if not query_norm:
        return 0.0, None
    query_lower = query_norm.strip().casefold()
    if not query_lower:
        return 0.0, None
    caption_norm = caption.strip().casefold()
    if caption_norm == query_lower:
        return 1.0, "caption"
    if query_lower in caption_norm:
        return 0.8, "caption"
    for keyword in extra_keywords:
        normalized = keyword.strip().casefold()
        if normalized and (query_lower in normalized or normalized in query_lower):
            return 0.7, "extra_keywords"
    for value in attributes.values():
        if not isinstance(value, str):
            continue
        normalized = value.strip().casefold()
        if normalized and (query_lower in normalized or normalized in query_lower):
            return 0.5, "attributes"
    return 0.0, None


def quality_score(
    *,
    media_type: str,
    preview_key: str | None,
    transcript: str,
    attributes: Mapping[str, Any],
    extra_keywords: Sequence[str],
    tags: Sequence[str],
) -> float:
    """适用字段完整度：按媒体类型适用项归一。"""
    total = 3
    passed = int(bool(attributes)) + int(bool(extra_keywords)) + int(len(tags) >= 3)
    if media_type in ("video", "audio"):
        total += 2
        passed += int(bool(preview_key)) + int(bool(transcript.strip()))
    return passed / total if total else 0.0


@lru_cache(maxsize=8192)
def _parse_created_at(created_at: str) -> datetime | None:
    try:
        return datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def freshness_score(created_at: str, now: datetime | None = None) -> float:
    created = _parse_created_at(created_at)
    if created is None:
        return 0.0
    reference = now if now is not None else datetime.now(UTC)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    age_days = max(0.0, (reference - created).total_seconds() / 86400.0)
    return clamp01(0.5 ** (age_days / FRESHNESS_HALF_LIFE_DAYS))


def usage_score(usage_count: int, max_usage: int) -> float:
    if usage_count <= 0 or max_usage <= 0:
        return 0.0
    return clamp01(math.log1p(usage_count) / math.log1p(max_usage))


def feature_values(data: FeatureInput) -> dict[str, float | None]:
    """计算全部特征；None 表示该特征缺失，计分时区分结构性缺失与临时不可用。"""
    exact_value, _ = exact_match_score(data.caption, data.extra_keywords, data.attributes, data.query_norm)
    return {
        "tag_coverage": tag_coverage(data.tags, data.extra_keywords, data.query_norm, data.terms),
        "text_sim": clamp01(data.text_sim) if data.text_sim is not None else None,
        "visual_sim": clamp01(data.visual_sim) if data.visual_sim is not None else None,
        "bm25_norm": clamp01(data.bm25_norm) if data.bm25_norm is not None else None,
        "field_exact": exact_value,
        "quality": quality_score(
            media_type=data.media_type,
            preview_key=data.preview_key,
            transcript=data.transcript,
            attributes=data.attributes,
            extra_keywords=data.extra_keywords,
            tags=data.tags,
        ),
        "freshness": freshness_score(data.created_at, data.now),
        "usage": usage_score(data.usage_count, data.max_usage),
    }


_RERANK_ITEMS = tuple(RERANK_WEIGHTS.items())


def _temporary_missing(data: FeatureInput, name: str) -> bool:
    if name == "text_sim":
        return data.text_temp_missing
    if name == "visual_sim":
        return data.visual_temp_missing
    return False


def score_candidate(data: FeatureInput, weights: Mapping[str, float] | None = None) -> float:
    """结构性缺失按 0 计入分母；仅临时缺失（模型不可用/向量未就绪）排除权重后归一化。"""
    items = _RERANK_ITEMS if weights is None else tuple(weights.items())
    values = feature_values(data)
    weighted = 0.0
    total_weight = 0.0
    for name, weight in items:
        value = values.get(name)
        if value is None:
            if _temporary_missing(data, name):
                continue
            value = 0.0
        weighted += float(weight) * value
        total_weight += float(weight)
    if total_weight <= 0.0:
        return 0.0
    return clamp01(weighted / total_weight)
