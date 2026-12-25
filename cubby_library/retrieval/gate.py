"""检索相关度准入门槛（docs/05 §3.4–3.5）：只让有可信匹配证据的候选进入结果。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from cubby_library.retrieval.constants import (
    AUDIO_TEXT_RELEVANCE_FLOORS,
    DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR,
    DEFAULT_IMAGE_QUERY_RELEVANCE_FLOOR,
    DEFAULT_IMAGE_SCENE_RELEVANCE_FLOOR,
    DEFAULT_TEXT_RELEVANCE_FLOOR,
    DEFAULT_VISUAL_RELEVANCE_FLOOR,
    DEFAULT_VISUAL_STRONG_RELEVANCE_FLOOR,
    DEFAULT_VISUAL_TEXT_CORROBORATION_FLOOR,
    DEFAULT_WEAK_AUDIO_TEXT_RELEVANCE_FLOOR,
    DEFAULT_WEAK_TEXT_RELEVANCE_FLOOR,
    DEFAULT_WEAK_VISUAL_RELEVANCE_FLOOR,
    IMAGE_QUERY_RELEVANCE_FLOORS,
    IMAGE_SCENE_RELEVANCE_FLOORS,
    LEXICAL_COVERAGE_FLOOR,
    SEMANTIC_RELATIVE_CUTOFF,
    TEXT_RELEVANCE_FLOORS,
    VISUAL_RELEVANCE_FLOORS,
    VISUAL_STRONG_RELEVANCE_FLOORS,
    VISUAL_TEXT_CORROBORATION_FLOORS,
    WEAK_AUDIO_TEXT_RELEVANCE_FLOORS,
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
    negated: bool = False
    ltr_score: float | None = None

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
            "negated": self.negated,
            "ltr_score": _optional_round(self.ltr_score),
        }


def _optional_round(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


def text_relevance_floor(model_name: str) -> float:
    return TEXT_RELEVANCE_FLOORS.get(model_name, DEFAULT_TEXT_RELEVANCE_FLOOR)


def audio_text_relevance_floor(model_name: str) -> float:
    return AUDIO_TEXT_RELEVANCE_FLOORS.get(model_name, DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR)


def visual_relevance_floor(model_name: str) -> float:
    return VISUAL_RELEVANCE_FLOORS.get(model_name, DEFAULT_VISUAL_RELEVANCE_FLOOR)


def visual_text_corroboration_floor(model_name: str) -> float:
    """按文本模型名解析纯视觉单独准入所需的最低文本佐证分（D-104）。"""
    return VISUAL_TEXT_CORROBORATION_FLOORS.get(model_name, DEFAULT_VISUAL_TEXT_CORROBORATION_FLOOR)


def weak_text_relevance_floor(model_name: str) -> float:
    return WEAK_TEXT_RELEVANCE_FLOORS.get(model_name, DEFAULT_WEAK_TEXT_RELEVANCE_FLOOR)


def weak_visual_relevance_floor(model_name: str) -> float:
    return WEAK_VISUAL_RELEVANCE_FLOORS.get(model_name, DEFAULT_WEAK_VISUAL_RELEVANCE_FLOOR)


def weak_audio_text_relevance_floor(model_name: str) -> float:
    return WEAK_AUDIO_TEXT_RELEVANCE_FLOORS.get(model_name, DEFAULT_WEAK_AUDIO_TEXT_RELEVANCE_FLOOR)


def image_query_relevance_floor(model_name: str) -> float:
    return IMAGE_QUERY_RELEVANCE_FLOORS.get(model_name, DEFAULT_IMAGE_QUERY_RELEVANCE_FLOOR)


def image_scene_relevance_floor(model_name: str) -> float:
    """传图搜图 similar_scene 同场景/同构图模式门槛（D-102），未知模型用保守默认。"""
    return IMAGE_SCENE_RELEVANCE_FLOORS.get(model_name, DEFAULT_IMAGE_SCENE_RELEVANCE_FLOOR)


def _lexical_rule_allows(cov: float, lexical_floor: float, semantic_supported: bool) -> bool:
    """词法豁免一致性条件（D-099）：须达覆盖门槛，且完全覆盖（≥1.0）或有语义支撑才豁免。"""
    if cov < lexical_floor:
        return False
    return cov >= 1.0 - 1e-9 or semantic_supported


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
    semantic_supported = (text_score is not None and text_score >= text_floor) or (
        visual_score is not None and visual_score >= visual_floor
    )
    if exact >= lexical_floor:
        return "field_exact"
    if tag_hit and _lexical_rule_allows(tag_cov, lexical_floor, semantic_supported):
        return "tag_coverage"
    if fulltext_hit and _lexical_rule_allows(fulltext_cov, lexical_floor, semantic_supported):
        return "fulltext_coverage"
    if text_score is not None and text_score >= text_floor:
        return "text_sim"
    if visual_score is not None and visual_score >= visual_floor:
        return "visual_sim"
    return None


_NEGATION_PREFIXES = ("无", "非", "不", "未")


def _negation_value_matches(value: str, term: str) -> bool:
    folded_value = value.strip().casefold()
    folded_term = term.strip().casefold()
    if not folded_value or not folded_term:
        return False
    if folded_value == folded_term:
        return True
    if len(folded_term) <= 1 or folded_value.startswith(_NEGATION_PREFIXES):
        return False
    return folded_term in folded_value


def is_negated_hit(tags: Sequence[str], keywords: Sequence[str], neg_terms: Sequence[str]) -> bool:
    """否定词只匹配标签与补充关键词，不误伤描述里的正常提及（如「无人声的背景音乐」）。"""
    values = [value for value in (*tags, *keywords) if value]
    return any(_negation_value_matches(value, term) for term in neg_terms for value in values)


def effective_neg_terms(neg_terms: Sequence[str], include_tags: Sequence[str]) -> tuple[str, ...]:
    """显式 include_tags 与否定词冲突时以显式标签参数优先，移除对应否定词（D-098）。"""
    return tuple(term for term in neg_terms if not is_negated_hit(include_tags, (), (term,)))


def _coverage_values(
    row: ScoringRow,
    query_norm: str,
    terms: Sequence[str],
    tags: Sequence[str],
    alt_terms: Sequence[Sequence[str]] = (),
) -> tuple[float, str | None, float, float]:
    exact, exact_field = exact_match_score(
        row.caption, row.extra_keywords, row.attributes, query_norm, row.source_filename
    )
    tag_cov = tag_coverage(tags, row.extra_keywords, query_norm, terms)
    fulltext_cov = fulltext_coverage(
        caption=row.caption,
        description=row.description,
        tags=tags,
        extra_keywords=row.extra_keywords,
        transcript=row.transcript,
        attributes=row.attributes,
        terms=terms,
        source_filename=row.source_filename,
        media_type=row.media_type,
    )
    if alt_terms:
        alt_tag, alt_fulltext = _alt_lexical_coverage(row, tags, query_norm, alt_terms)
        tag_cov = max(tag_cov, alt_tag)
        fulltext_cov = max(fulltext_cov, alt_fulltext)
    return exact, exact_field, tag_cov, fulltext_cov


def _resolve_matched_by(
    *,
    negated: bool,
    direct_hit: bool,
    exact: float,
    tag_cov: float,
    fulltext_cov: float,
    tag_hit: bool,
    fulltext_hit: bool,
    text_score: float | None,
    visual_score: float | None,
    effective_text_floor: float,
    visual_floor: float,
    lexical_floor: float,
) -> str | None:
    if negated:
        return None
    if direct_hit:
        return "field_exact"
    return _matched_rule(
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


def visual_strong_relevance_floor(model_name: str) -> float:
    """按视觉模型名解析免文本佐证的强视觉余弦线（D-104）。"""
    return VISUAL_STRONG_RELEVANCE_FLOORS.get(model_name, DEFAULT_VISUAL_STRONG_RELEVANCE_FLOOR)


def _blocked_weak_visual_only(
    evidence: AdmissionEvidence, corroboration_floor: float, strong_visual_floor: float
) -> bool:
    """零词法覆盖的弱视觉擦线且文本塔明确低于佐证线时不单独准入；强视觉或文本降级不拦截。"""
    if evidence.matched_by != "visual_sim" or evidence.tag_coverage > 0.0 or evidence.fulltext_coverage > 0.0:
        return False
    if evidence.visual_sim is None or evidence.visual_sim >= strong_visual_floor:
        return False
    return evidence.text_sim is not None and evidence.text_sim < corroboration_floor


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
    neg_terms: Sequence[str] = (),
    direct_hit: bool = False,
    alt_terms: Sequence[Sequence[str]] = (),
    text_corroboration_floor: float | None = None,
    strong_visual_floor: float | None = None,
) -> AdmissionEvidence:
    """计算准入证据：否定阻断优先于直达与词法/语义豁免，纯视觉擦线需文本佐证，保留原始证据。"""
    effective_text_floor = (
        audio_text_floor if row.media_type == "audio" and audio_text_floor is not None else text_floor
    )
    evidence = _gate_outcome(
        row,
        query_norm,
        terms,
        tags,
        tag_hit,
        fulltext_hit,
        text_score,
        visual_score,
        effective_text_floor,
        visual_floor,
        lexical_floor,
        neg_terms,
        direct_hit,
        alt_terms,
    )
    corr_floor = (
        DEFAULT_VISUAL_TEXT_CORROBORATION_FLOOR if text_corroboration_floor is None else text_corroboration_floor
    )
    strong_floor = DEFAULT_VISUAL_STRONG_RELEVANCE_FLOOR if strong_visual_floor is None else strong_visual_floor
    if _blocked_weak_visual_only(evidence, corr_floor, strong_floor):
        return replace(evidence, admitted=False, matched_by=None)
    return evidence


def _alt_lexical_coverage(
    row: ScoringRow, tags: Sequence[str], query_norm: str, alt_terms: Sequence[Sequence[str]]
) -> tuple[float, float]:
    """各组变体词项在各自独立分母下的最大覆盖（D-102），绝不把变体词混进主分母稀释。"""
    best_tag, best_fulltext = 0.0, 0.0
    for terms in alt_terms:
        if not terms:
            continue
        tag_cov = tag_coverage(tags, row.extra_keywords, query_norm, terms)
        ft_cov = fulltext_coverage(
            caption=row.caption,
            description=row.description,
            tags=tags,
            extra_keywords=row.extra_keywords,
            transcript=row.transcript,
            attributes=row.attributes,
            terms=terms,
            source_filename=row.source_filename,
            media_type=row.media_type,
        )
        best_tag = max(best_tag, tag_cov)
        best_fulltext = max(best_fulltext, ft_cov)
    return best_tag, best_fulltext


def _gate_outcome(
    row: ScoringRow,
    query_norm: str,
    terms: Sequence[str],
    tags: Sequence[str],
    tag_hit: bool,
    fulltext_hit: bool,
    text_score: float | None,
    visual_score: float | None,
    effective_text_floor: float,
    visual_floor: float,
    lexical_floor: float,
    neg_terms: Sequence[str],
    direct_hit: bool,
    alt_terms: Sequence[Sequence[str]] = (),
) -> AdmissionEvidence:
    exact, exact_field, tag_cov, fulltext_cov = _coverage_values(row, query_norm, terms, tags, alt_terms)
    negated = is_negated_hit(tags, row.extra_keywords, neg_terms)
    matched_by = _resolve_matched_by(
        negated=negated,
        direct_hit=direct_hit,
        exact=exact,
        tag_cov=tag_cov,
        fulltext_cov=fulltext_cov,
        tag_hit=tag_hit,
        fulltext_hit=fulltext_hit,
        text_score=text_score,
        visual_score=visual_score,
        effective_text_floor=effective_text_floor,
        visual_floor=visual_floor,
        lexical_floor=lexical_floor,
    )
    return AdmissionEvidence(
        admitted=matched_by is not None and not negated,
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
        negated=negated,
    )


def semantic_cutoff_allows(
    matched_by: str | None,
    semantic: float | None,
    top_semantic: float | None,
    ratio: float = SEMANTIC_RELATIVE_CUTOFF,
) -> bool:
    """词法豁免与 text_sim（已达文本绝对门槛）始终保留；只对 visual_sim 候选做相对比例截断（D-098）。"""
    if matched_by != "visual_sim":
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
    neg_terms: Sequence[str] = (),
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
            neg_terms=neg_terms,
        )
        if evidence.admitted:
            admitted.add(row.asset_id)
    return admitted
