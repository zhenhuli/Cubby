"""检索相关度准入门槛（docs/05 §3.4–3.5）：只让有可信匹配证据的候选进入结果。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from cubby_library.retrieval.constants import (
    AUDIO_TEXT_RELEVANCE_FLOORS,
    DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR,
    DEFAULT_IMAGE_QUERY_RELEVANCE_FLOOR,
    DEFAULT_TEXT_RELEVANCE_FLOOR,
    DEFAULT_VISUAL_RELEVANCE_FLOOR,
    DEFAULT_WEAK_TEXT_RELEVANCE_FLOOR,
    DEFAULT_WEAK_VISUAL_RELEVANCE_FLOOR,
    IMAGE_QUERY_RELEVANCE_FLOORS,
    LEXICAL_ADMISSION_RULES,
    LEXICAL_COVERAGE_FLOOR,
    SEMANTIC_RELATIVE_CUTOFF,
    TEXT_RELEVANCE_FLOORS,
    VISUAL_RELEVANCE_FLOORS,
    WEAK_TEXT_RELEVANCE_FLOORS,
    WEAK_VISUAL_RELEVANCE_FLOORS,
)
from cubby_library.retrieval.features import exact_match_score, fulltext_coverage, tag_coverage
from cubby_library.storage.assets import ScoringRow


@dataclass(frozen=True)
class AdmissionEvidence:
    """单个候选的准入门槛证据；只用于内部诊断与评测，不进入公开响应。"""

    admitted: bool
    matched_by: str | None
    field_exact: float
    exact_field: str | None
    tag_coverage: float
    fulltext_coverage: float
    tag_route_hit: bool
    fulltext_route_hit: bool
    text_sim: float | None
    visual_sim: float | None
    text_floor: float
    visual_floor: float
    lexical_floor: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "admitted": self.admitted,
            "matched_by": self.matched_by,
            "field_exact": round(self.field_exact, 6),
            "exact_field": self.exact_field,
            "tag_coverage": round(self.tag_coverage, 6),
            "fulltext_coverage": round(self.fulltext_coverage, 6),
            "tag_route_hit": self.tag_route_hit,
            "fulltext_route_hit": self.fulltext_route_hit,
            "text_sim": _optional_round(self.text_sim),
            "visual_sim": _optional_round(self.visual_sim),
            "text_floor": self.text_floor,
            "visual_floor": self.visual_floor,
            "lexical_floor": self.lexical_floor,
        }


def _optional_round(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


def text_relevance_floor(model_name: str) -> float:
    return TEXT_RELEVANCE_FLOORS.get(model_name, DEFAULT_TEXT_RELEVANCE_FLOOR)


def audio_text_relevance_floor(model_name: str) -> float:
    return AUDIO_TEXT_RELEVANCE_FLOORS.get(model_name, DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR)


def visual_relevance_floor(model_name: str) -> float:
    return VISUAL_RELEVANCE_FLOORS.get(model_name, DEFAULT_VISUAL_RELEVANCE_FLOOR)


def weak_text_relevance_floor(model_name: str) -> float:
    return WEAK_TEXT_RELEVANCE_FLOORS.get(model_name, DEFAULT_WEAK_TEXT_RELEVANCE_FLOOR)


def weak_visual_relevance_floor(model_name: str) -> float:
    return WEAK_VISUAL_RELEVANCE_FLOORS.get(model_name, DEFAULT_WEAK_VISUAL_RELEVANCE_FLOOR)


def image_query_relevance_floor(model_name: str) -> float:
    return IMAGE_QUERY_RELEVANCE_FLOORS.get(model_name, DEFAULT_IMAGE_QUERY_RELEVANCE_FLOOR)


def _matched_rule(
    *,
    exact: float,
    tag_cov: float,
    fulltext_cov: float,
    tag_hit: bool,
    fulltext_hit: bool,
    text_score: float | None,
    visual_score: float | None,
    text_floor: float,
    visual_floor: float,
    lexical_floor: float,
) -> str | None:
    if exact >= lexical_floor:
        return "field_exact"
    if tag_hit and tag_cov >= lexical_floor:
        return "tag_coverage"
    if fulltext_hit and fulltext_cov >= lexical_floor:
        return "fulltext_coverage"
    if text_score is not None and text_score >= text_floor:
        return "text_sim"
    if visual_score is not None and visual_score >= visual_floor:
        return "visual_sim"
    return None


def _coverage_values(
    row: ScoringRow, query_norm: str, terms: Sequence[str], tags: Sequence[str]
) -> tuple[float, str | None, float, float]:
    exact, exact_field = exact_match_score(row.caption, row.extra_keywords, row.attributes, query_norm)
    tag_cov = tag_coverage(tags, row.extra_keywords, query_norm, terms)
    fulltext_cov = fulltext_coverage(
        caption=row.caption,
        description=row.description,
        tags=tags,
        extra_keywords=row.extra_keywords,
        transcript=row.transcript,
        attributes=row.attributes,
        terms=terms,
    )
    return exact, exact_field, tag_cov, fulltext_cov


def admission_evidence(
    row: ScoringRow,
    *,
    query_norm: str,
    terms: Sequence[str],
    tags: Sequence[str],
    tag_hit: bool,
    fulltext_hit: bool,
    text_score: float | None,
    visual_score: float | None,
    text_floor: float,
    visual_floor: float,
    lexical_floor: float = LEXICAL_COVERAGE_FLOOR,
    audio_text_floor: float | None = None,
) -> AdmissionEvidence:
    """计算准入证据；词法豁免优先级与 D-078 一致，并保留全部原始证据供排障。"""
    exact, exact_field, tag_cov, fulltext_cov = _coverage_values(row, query_norm, terms, tags)
    effective_text_floor = (
        audio_text_floor if row.media_type == "audio" and audio_text_floor is not None else text_floor
    )
    matched_by = _matched_rule(
        exact=exact,
        tag_cov=tag_cov,
        fulltext_cov=fulltext_cov,
        tag_hit=tag_hit,
        fulltext_hit=fulltext_hit,
        text_score=text_score,
        visual_score=visual_score,
        text_floor=effective_text_floor,
        visual_floor=visual_floor,
        lexical_floor=lexical_floor,
    )
    return AdmissionEvidence(
        admitted=matched_by is not None,
        matched_by=matched_by,
        field_exact=exact,
        exact_field=exact_field,
        tag_coverage=tag_cov,
        fulltext_coverage=fulltext_cov,
        tag_route_hit=tag_hit,
        fulltext_route_hit=fulltext_hit,
        text_sim=text_score,
        visual_sim=visual_score,
        text_floor=effective_text_floor,
        visual_floor=visual_floor,
        lexical_floor=lexical_floor,
    )


def semantic_cutoff_allows(
    matched_by: str | None,
    semantic: float | None,
    top_semantic: float | None,
    ratio: float = SEMANTIC_RELATIVE_CUTOFF,
) -> bool:
    """词法豁免候选始终保留；仅语义准入候选需达到本次最高语义相似度的相对比例。"""
    if matched_by in LEXICAL_ADMISSION_RULES:
        return True
    if semantic is None or top_semantic is None or top_semantic <= 0.0:
        return True
    return semantic >= top_semantic * ratio


def admitted_asset_ids(
    rows: Sequence[ScoringRow],
    *,
    query_norm: str,
    terms: Sequence[str],
    tags_map: Mapping[str, Sequence[str]],
    tag_ids: Sequence[str],
    fulltext_ids: Sequence[str],
    text_scores: Mapping[str, float],
    visual_scores: Mapping[str, float],
    text_floor: float,
    visual_floor: float,
    lexical_floor: float = LEXICAL_COVERAGE_FLOOR,
    audio_text_floor: float | None = None,
) -> set[str]:
    """返回通过准入门槛的资产：覆盖率足够的词法命中，或语义相似度达到对应模型阈值。"""
    tag_hit_ids = set(tag_ids)
    fulltext_hit_ids = set(fulltext_ids)
    admitted: set[str] = set()
    for row in rows:
        evidence = admission_evidence(
            row,
            query_norm=query_norm,
            terms=terms,
            tags=tags_map.get(row.asset_id, ()),
            tag_hit=row.asset_id in tag_hit_ids,
            fulltext_hit=row.asset_id in fulltext_hit_ids,
            text_score=text_scores.get(row.asset_id),
            visual_score=visual_scores.get(row.asset_id),
            text_floor=text_floor,
            visual_floor=visual_floor,
            lexical_floor=lexical_floor,
            audio_text_floor=audio_text_floor,
        )
        if evidence.admitted:
            admitted.add(row.asset_id)
    return admitted
