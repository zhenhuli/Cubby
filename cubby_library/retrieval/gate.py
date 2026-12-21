"""检索相关度准入门槛（docs/05 §3.4–3.5）：只让有可信匹配证据的候选进入结果。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from cubby_library.retrieval.constants import (
    DEFAULT_TEXT_RELEVANCE_FLOOR,
    DEFAULT_VISUAL_RELEVANCE_FLOOR,
    LEXICAL_COVERAGE_FLOOR,
    TEXT_RELEVANCE_FLOORS,
    VISUAL_RELEVANCE_FLOORS,
)
from cubby_library.retrieval.features import exact_match_score, fulltext_coverage, tag_coverage
from cubby_library.storage.assets import ScoringRow


def text_relevance_floor(model_name: str) -> float:
    return TEXT_RELEVANCE_FLOORS.get(model_name, DEFAULT_TEXT_RELEVANCE_FLOOR)


def visual_relevance_floor(model_name: str) -> float:
    return VISUAL_RELEVANCE_FLOORS.get(model_name, DEFAULT_VISUAL_RELEVANCE_FLOOR)


def _has_lexical_evidence(
    row: ScoringRow,
    *,
    query_norm: str,
    terms: Sequence[str],
    tags: Sequence[str],
    tag_hit: bool,
    fulltext_hit: bool,
    lexical_floor: float,
) -> bool:
    exact, _field = exact_match_score(row.caption, row.extra_keywords, row.attributes, query_norm)
    if exact >= lexical_floor:
        return True
    if tag_hit and tag_coverage(tags, row.extra_keywords, query_norm, terms) >= lexical_floor:
        return True
    return bool(
        fulltext_hit
        and fulltext_coverage(
            caption=row.caption,
            description=row.description,
            tags=tags,
            extra_keywords=row.extra_keywords,
            transcript=row.transcript,
            attributes=row.attributes,
            terms=terms,
        )
        >= lexical_floor
    )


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
) -> set[str]:
    """返回通过准入门槛的资产：覆盖率足够的词法命中，或语义相似度达到对应模型阈值。"""
    tag_hit_ids = set(tag_ids)
    fulltext_hit_ids = set(fulltext_ids)
    admitted: set[str] = set()
    for row in rows:
        if _has_lexical_evidence(
            row,
            query_norm=query_norm,
            terms=terms,
            tags=tags_map.get(row.asset_id, ()),
            tag_hit=row.asset_id in tag_hit_ids,
            fulltext_hit=row.asset_id in fulltext_hit_ids,
            lexical_floor=lexical_floor,
        ):
            admitted.add(row.asset_id)
            continue
        text_score = text_scores.get(row.asset_id)
        if text_score is not None and text_score >= text_floor:
            admitted.add(row.asset_id)
            continue
        visual_score = visual_scores.get(row.asset_id)
        if visual_score is not None and visual_score >= visual_floor:
            admitted.add(row.asset_id)
    return admitted
