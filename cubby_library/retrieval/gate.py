"""检索相关度准入门槛（docs/05 §3.4–3.5）：只让有可信匹配证据的候选进入结果。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from cubby_library.retrieval.constants import (
    DEFAULT_TEXT_RELEVANCE_FLOOR,
    DEFAULT_VISUAL_RELEVANCE_FLOOR,
    TEXT_RELEVANCE_FLOORS,
    VISUAL_RELEVANCE_FLOORS,
)
from cubby_library.retrieval.features import exact_match_score
from cubby_library.storage.assets import ScoringRow


def text_relevance_floor(model_name: str) -> float:
    return TEXT_RELEVANCE_FLOORS.get(model_name, DEFAULT_TEXT_RELEVANCE_FLOOR)


def visual_relevance_floor(model_name: str) -> float:
    return VISUAL_RELEVANCE_FLOORS.get(model_name, DEFAULT_VISUAL_RELEVANCE_FLOOR)


def _has_lexical_evidence(row: ScoringRow, query_norm: str, lexical_ids: set[str]) -> bool:
    if row.asset_id in lexical_ids:
        return True
    exact, _field = exact_match_score(row.caption, row.extra_keywords, row.attributes, query_norm)
    return exact > 0.0


def admitted_asset_ids(
    rows: Sequence[ScoringRow],
    *,
    query_norm: str,
    tag_ids: Sequence[str],
    fulltext_ids: Sequence[str],
    text_scores: Mapping[str, float],
    visual_scores: Mapping[str, float],
    text_floor: float,
    visual_floor: float,
) -> set[str]:
    """返回通过准入门槛的资产：精确/标签/全文命中，或语义相似度达到对应模型阈值。"""
    lexical_ids = set(tag_ids) | set(fulltext_ids)
    admitted: set[str] = set()
    for row in rows:
        if _has_lexical_evidence(row, query_norm, lexical_ids):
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
