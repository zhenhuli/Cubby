"""重排特征计算与加权归一化（docs/05 §3.4，权重见 retrieval/constants.py）。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from cubby_library.retrieval.constants import (
    DEFAULT_VISUAL_SEMANTIC_GAIN,
    FRESHNESS_HALF_LIFE_DAYS,
    KEYWORD_WEIGHT,
    RERANK_WEIGHTS,
    TAG_WEIGHT,
    VISUAL_SEMANTIC_GAINS,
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
    visual_gain: float = 1.0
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


def _field_coverage(value: str, query: str) -> float:
    """字段与查询的双向包含覆盖率；字段值只是长查询中的短词时按占比折算。"""
    folded_value = value.strip().casefold()
    folded_query = query.strip().casefold()
    if not folded_value or not folded_query:
        return 0.0
    if folded_value == folded_query:
        return 1.0
    if folded_query in folded_value:
        return len(folded_query) / len(folded_value)
    if folded_value in folded_query:
        return len(folded_value) / len(folded_query)
    return 0.0


def _best_field_match(
    caption: str,
    extra_keywords: Sequence[str],
    attributes: Mapping[str, Any],
    query_lower: str,
) -> tuple[float, str | None]:
    caption_coverage = _field_coverage(caption, query_lower)
    best = (1.0 if caption_coverage == 1.0 else 0.8 * caption_coverage, "caption" if caption_coverage else None)
    for keyword in extra_keywords:
        score = 0.7 * _field_coverage(keyword, query_lower)
        if score > best[0]:
            best = (score, "extra_keywords")
    for value in attributes.values():
        if isinstance(value, str):
            score = 0.5 * _field_coverage(value, query_lower)
            if score > best[0]:
                best = (score, "attributes")
    return best if best[0] > 0.0 else (0.0, None)


def exact_match_score(
    caption: str,
    extra_keywords: Sequence[str],
    attributes: Mapping[str, Any],
    query_norm: str,
) -> tuple[float, str | None]:
    """返回 (field_exact 分数, 命中字段名)；部分包含按字符覆盖率折算，避免短关键词拿满分。"""
    if not query_norm.strip():
        return 0.0, None
    return _best_field_match(caption, extra_keywords, attributes, query_norm.strip().casefold())


def fulltext_coverage(
    *,
    caption: str,
    description: str,
    tags: Sequence[str],
    extra_keywords: Sequence[str],
    transcript: str,
    attributes: Mapping[str, Any],
    terms: Sequence[str],
) -> float:
    """全文/标签词覆盖查询切词的比例（与 BM25 覆盖率折算共用口径）。"""
    if not terms:
        return 0.0
    parts = [
        caption,
        description,
        " ".join(tags),
        " ".join(extra_keywords),
        transcript,
        " ".join(str(value) for value in attributes.values() if value is not None),
    ]
    text = " ".join(parts).lower()
    matched = sum(1 for term in terms if term.lower() in text)
    return matched / len(terms)


def visual_semantic_gain(model_name: str) -> float:
    return VISUAL_SEMANTIC_GAINS.get(model_name, DEFAULT_VISUAL_SEMANTIC_GAIN)


def semantic_similarity(
    text_sim: float | None,
    visual_sim: float | None,
    visual_gain: float = 1.0,
) -> float | None:
    """在统一语义块内取文本与校准后视觉的最强证据，避免图片/视频双计而音频只有文本。"""
    text = clamp01(text_sim) if text_sim is not None else None
    visual = clamp01(visual_sim) if visual_sim is not None else None
    scaled_visual = clamp01(visual * max(0.0, visual_gain)) if visual is not None else None
    if text is not None and scaled_visual is not None:
        return max(text, scaled_visual)
    if text is not None:
        return text
    return scaled_visual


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
    text_value = clamp01(data.text_sim) if data.text_sim is not None else None
    visual_value = clamp01(data.visual_sim) if data.visual_sim is not None else None
    return {
        "tag_coverage": tag_coverage(data.tags, data.extra_keywords, data.query_norm, data.terms),
        "semantic_sim": semantic_similarity(text_value, visual_value, data.visual_gain),
        "text_sim": text_value,
        "visual_sim": visual_value,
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
    if name == "semantic_sim":
        both_absent = data.text_sim is None and data.visual_sim is None
        return both_absent and (data.text_temp_missing or data.visual_temp_missing)
    return False


@dataclass(frozen=True)
class FeatureLine:
    """单项重排特征的权重、取值与对最终分的贡献，供内部诊断使用。"""

    weight: float
    value: float | None
    status: str
    effective_value: float | None
    weight_share: float
    contribution: float


@dataclass(frozen=True)
class CandidateScore:
    """候选重排得分的完整分解；score 与 score_candidate 的结果一致。"""

    score: float
    total_weight: float
    values: dict[str, float | None]
    lines: dict[str, FeatureLine]

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 6),
            "total_weight": round(self.total_weight, 6),
            "values": {name: _optional_round(value) for name, value in self.values.items()},
            "lines": {
                name: {
                    "weight": round(line.weight, 6),
                    "value": _optional_round(line.value),
                    "status": line.status,
                    "effective_value": _optional_round(line.effective_value),
                    "weight_share": round(line.weight_share, 6),
                    "contribution": round(line.contribution, 6),
                }
                for name, line in self.lines.items()
            },
        }


def _optional_round(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


def explain_candidate(data: FeatureInput, weights: Mapping[str, float] | None = None) -> CandidateScore:
    """结构性缺失按 0 计入分母；仅临时缺失（模型不可用/向量未就绪）排除权重后归一化。"""
    items = _RERANK_ITEMS if weights is None else tuple(weights.items())
    values = feature_values(data)
    statuses: dict[str, str] = {}
    effective: dict[str, float] = {}
    weighted = 0.0
    total_weight = 0.0
    for name, weight in items:
        value = values.get(name)
        if value is None:
            if _temporary_missing(data, name):
                statuses[name] = "temporary_missing"
                continue
            statuses[name] = "structural_missing"
            value = 0.0
        else:
            statuses[name] = "scored"
        effective[name] = float(value)
        weighted += float(weight) * float(value)
        total_weight += float(weight)
    score = clamp01(weighted / total_weight) if total_weight > 0.0 else 0.0
    lines: dict[str, FeatureLine] = {}
    for name, weight in items:
        status = statuses[name]
        if status == "temporary_missing":
            lines[name] = FeatureLine(float(weight), None, status, None, 0.0, 0.0)
            continue
        share = float(weight) / total_weight if total_weight > 0.0 else 0.0
        value_eff = effective[name]
        lines[name] = FeatureLine(
            float(weight),
            values.get(name),
            status,
            value_eff,
            share,
            share * value_eff,
        )
    return CandidateScore(score=score, total_weight=total_weight, values=values, lines=lines)


def score_candidate(data: FeatureInput, weights: Mapping[str, float] | None = None) -> float:
    """结构性缺失按 0 计入分母；仅临时缺失（模型不可用/向量未就绪）排除权重后归一化。"""
    return explain_candidate(data, weights).score
