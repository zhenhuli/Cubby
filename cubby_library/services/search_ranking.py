"""查询检索的候选准入、特征拼装与重排（docs/05 §3.4–3.5，D-100 双模式）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from cubby_library.retrieval import constants as retr_constants
from cubby_library.retrieval.constants import (
    VARIANT_SUPPORT_BONUS,
    VARIANT_SUPPORT_BONUS_MAX_HITS,
    WEAK_FALLBACK_MAX_ITEMS,
)
from cubby_library.retrieval.features import (
    CandidateScore,
    FeatureInput,
    clamp01,
    explain_candidate,
    fulltext_coverage,
    score_candidate,
    semantic_similarity,
    tag_coverage,
    visual_semantic_gain,
)
from cubby_library.retrieval.gate import (
    AdmissionEvidence,
    admission_evidence,
    audio_text_relevance_floor,
    semantic_cutoff_allows,
    text_relevance_floor,
    visual_relevance_floor,
    visual_strong_relevance_floor,
    visual_text_corroboration_floor,
    weak_audio_text_relevance_floor,
    weak_text_relevance_floor,
    weak_visual_relevance_floor,
)
from cubby_library.retrieval.ltr import LtrParams, load_ltr_params
from cubby_library.retrieval.routes import FulltextRouteResult
from cubby_library.services.search_diagnostics import build_ranking_diagnostics
from cubby_library.services.search_ltr import LtrEvalContext, apply_ltr_to_evidence
from cubby_library.storage.assets import ScoringRow
from cubby_library.storage.embeddings import VectorPresence, load_presence_for_assets
from cubby_library.storage.usage import count_usage_by_asset


@dataclass(frozen=True)
class ScoringContext:
    query_norm: str
    terms: Sequence[str]
    bm25: Mapping[str, float]
    text_scores: Mapping[str, float]
    visual_scores: Mapping[str, float]
    usage_counts: Mapping[str, int]
    max_usage: int
    now: datetime
    text_unavailable: bool
    visual_unavailable: bool
    presence: VectorPresence
    visual_gain: float
    alt_terms: tuple[tuple[str, ...], ...] = ()
    variant_support: Mapping[str, int] = field(default_factory=dict)
    direct_hit_ids: Collection[str] = frozenset()


@dataclass(frozen=True)
class RankingInputs:
    """一次查询重排所需的查询、四路召回与模型配置，便于在排序与诊断间复用。"""

    query_norm: str
    terms: Sequence[str]
    sort: str
    fused: Mapping[str, float]
    tag_ids: Sequence[str]
    fulltext_result: FulltextRouteResult
    text_scores: Mapping[str, float]
    visual_scores: Mapping[str, float]
    notes: Sequence[str]
    text_model: str
    image_model: str
    route_ids: Mapping[str, Sequence[str]] | None = None
    neg_terms: Sequence[str] = ()
    direct_hit_ids: Collection[str] = frozenset()
    view_scores: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    ranker_mode: str | None = None
    ltr_params: LtrParams | None = None
    alt_terms: tuple[tuple[str, ...], ...] = ()
    variant_support: Mapping[str, int] = field(default_factory=dict)


def _fulltext_coverage(row: ScoringRow, tags: Sequence[str], terms: Sequence[str]) -> float:
    return fulltext_coverage(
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


def bm25_normalized(
    fulltext: FulltextRouteResult,
    rows: Mapping[str, ScoringRow],
    tags_map: Mapping[str, list[str]],
    terms: Sequence[str],
) -> dict[str, float]:
    values = {asset_id: fulltext.bm25_raw[asset_id] for asset_id in fulltext.ids if asset_id in fulltext.bm25_raw}
    if not values:
        return {}
    low = min(values.values())
    high = max(values.values())
    if high - low <= 1e-12:
        base = {asset_id: 1.0 for asset_id in values}
    else:
        base = {asset_id: (value - low) / (high - low) for asset_id, value in values.items()}
    result: dict[str, float] = {}
    for asset_id, norm in base.items():
        row = rows.get(asset_id)
        if row is None:
            continue
        coverage = _fulltext_coverage(row, tags_map.get(asset_id, []), terms)
        result[asset_id] = norm * coverage * coverage
    return result


def _feature_input(row: ScoringRow, tags: Sequence[str], ctx: ScoringContext) -> FeatureInput:
    has_text, has_image, _text_failed, _image_failed = ctx.presence.flags(row.asset_id)
    tag_cov_override: float | None = None
    if ctx.alt_terms:
        base_cov = tag_coverage(tags, row.extra_keywords, ctx.query_norm, ctx.terms)
        extra_covs = [tag_coverage(tags, row.extra_keywords, ctx.query_norm, t) for t in ctx.alt_terms if t]
        tag_cov_override = max([base_cov, *extra_covs])
    return FeatureInput(
        media_type=row.media_type,
        caption=row.caption,
        extra_keywords=row.extra_keywords,
        attributes=row.attributes,
        transcript=row.transcript,
        preview_key=row.preview_key,
        tags=tags,
        created_at=row.created_at,
        query_norm=ctx.query_norm,
        terms=ctx.terms,
        text_sim=ctx.text_scores.get(row.asset_id),
        visual_sim=ctx.visual_scores.get(row.asset_id),
        bm25_norm=ctx.bm25.get(row.asset_id),
        text_temp_missing=ctx.text_unavailable or not has_text,
        visual_temp_missing=ctx.visual_unavailable or (row.media_type != "audio" and not has_image),
        visual_gain=ctx.visual_gain,
        usage_count=ctx.usage_counts.get(row.asset_id, 0),
        max_usage=ctx.max_usage,
        now=ctx.now,
        source_filename=row.source_filename,
        tag_cov_override=tag_cov_override,
    )


def _scoring_context(
    conn: sqlite3.Connection,
    scoring_rows: Mapping[str, ScoringRow],
    tags_map: Mapping[str, list[str]],
    inputs: RankingInputs,
    presence: VectorPresence,
) -> ScoringContext:
    usage_counts = count_usage_by_asset(conn)
    return ScoringContext(
        query_norm=inputs.query_norm,
        terms=inputs.terms,
        bm25=bm25_normalized(inputs.fulltext_result, scoring_rows, tags_map, inputs.terms),
        text_scores=inputs.text_scores,
        visual_scores=inputs.visual_scores,
        usage_counts=usage_counts,
        max_usage=max(usage_counts.values(), default=0),
        now=datetime.now(UTC),
        text_unavailable="vector: unavailable" in inputs.notes,
        visual_unavailable="visual: unavailable" in inputs.notes,
        presence=presence,
        visual_gain=visual_semantic_gain(inputs.image_model),
        alt_terms=inputs.alt_terms,
        variant_support=inputs.variant_support,
        direct_hit_ids=inputs.direct_hit_ids,
    )


def _variant_bonus_for(asset_id: str, ctx: ScoringContext) -> float:
    """补充变体多路一致命中的固定小加分（直达候选不加，LTR 与 created_at 排序不使用此分）。"""
    if asset_id in ctx.direct_hit_ids:
        return 0.0
    hits = min(ctx.variant_support.get(asset_id, 0), VARIANT_SUPPORT_BONUS_MAX_HITS)
    return hits * VARIANT_SUPPORT_BONUS


def _score_fused(
    scoring_rows: Mapping[str, ScoringRow],
    tags_map: Mapping[str, list[str]],
    fused: Mapping[str, float],
    ctx: ScoringContext,
    *,
    explain: bool = False,
) -> tuple[list[tuple[float, ScoringRow]], dict[str, CandidateScore]]:
    scored: list[tuple[float, ScoringRow]] = []
    details: dict[str, CandidateScore] = {}
    for asset_id in fused:
        row = scoring_rows.get(asset_id)
        if row is None:
            continue
        data = _feature_input(row, tags_map.get(asset_id, []), ctx)
        bonus = _variant_bonus_for(asset_id, ctx)
        if explain:
            detail = explain_candidate(data)
            if bonus:
                detail = replace(detail, score=clamp01(detail.score + bonus))
            details[asset_id] = detail
            scored.append((detail.score, row))
        else:
            score = score_candidate(data)
            scored.append((clamp01(score + bonus) if bonus else score, row))
    return scored, details


def _order_rows(
    scored: Sequence[tuple[float, ScoringRow]],
    sort: str,
    *,
    direct_hit_ids: Collection[str] = frozenset(),
) -> list[ScoringRow]:
    rows = [row for _, row in scored]
    by_id = sorted(rows, key=lambda item: item.asset_id)
    if sort == "created_at_asc":
        return sorted(by_id, key=lambda item: item.created_at)
    if sort == "created_at_desc":
        return sorted(by_id, key=lambda item: item.created_at, reverse=True)
    score_map = {row.asset_id: score for score, row in scored}
    by_time = sorted(by_id, key=lambda item: item.created_at, reverse=True)
    direct_set = set(direct_hit_ids)
    by_time.sort(key=lambda item: (0 if item.asset_id in direct_set else 1, -score_map.get(item.asset_id, 0.0)))
    return by_time


def _admitted_fused(
    inputs: RankingInputs,
    scoring_rows: Mapping[str, ScoringRow],
    evidence_map: Mapping[str, AdmissionEvidence],
    *,
    skip_relative_cutoff: bool = False,
) -> dict[str, float]:
    admitted: dict[str, float] = {}
    semantic_by_id: dict[str, float | None] = {}
    visual_gain = visual_semantic_gain(inputs.image_model)
    for asset_id, score in inputs.fused.items():
        row = scoring_rows.get(asset_id)
        evidence = evidence_map.get(asset_id)
        if row is None or evidence is None or not evidence.admitted:
            continue
        admitted[asset_id] = score
        semantic_by_id[asset_id] = semantic_similarity(
            inputs.text_scores.get(asset_id),
            inputs.visual_scores.get(asset_id),
            visual_gain,
        )
    if skip_relative_cutoff:
        return admitted
    return _relative_cutoff_fused(admitted, evidence_map, semantic_by_id)


def _relative_cutoff_fused(
    admitted: Mapping[str, float],
    evidence_map: Mapping[str, AdmissionEvidence],
    semantic_by_id: Mapping[str, float | None],
) -> dict[str, float]:
    top_semantic = max((value for value in semantic_by_id.values() if value is not None), default=None)
    return {
        asset_id: score
        for asset_id, score in admitted.items()
        if semantic_cutoff_allows(
            evidence_map[asset_id].matched_by if asset_id in evidence_map else None,
            semantic_by_id.get(asset_id),
            top_semantic,
        )
    }


def _gate_evidence_map(
    scoring_rows: Mapping[str, ScoringRow],
    tags_map: Mapping[str, list[str]],
    inputs: RankingInputs,
) -> dict[str, AdmissionEvidence]:
    tag_set = set(inputs.tag_ids)
    fulltext_set = set(inputs.fulltext_result.ids)
    text_floor = text_relevance_floor(inputs.text_model)
    audio_text_floor = audio_text_relevance_floor(inputs.text_model)
    visual_floor = visual_relevance_floor(inputs.image_model)
    result: dict[str, AdmissionEvidence] = {}
    for row in scoring_rows.values():
        result[row.asset_id] = admission_evidence(
            row,
            query_norm=inputs.query_norm,
            terms=inputs.terms,
            tags=tags_map.get(row.asset_id, ()),
            tag_hit=row.asset_id in tag_set,
            fulltext_hit=row.asset_id in fulltext_set,
            text_score=inputs.text_scores.get(row.asset_id),
            visual_score=inputs.visual_scores.get(row.asset_id),
            text_floor=text_floor,
            visual_floor=visual_floor,
            audio_text_floor=audio_text_floor,
            neg_terms=inputs.neg_terms,
            direct_hit=row.asset_id in inputs.direct_hit_ids,
            alt_terms=inputs.alt_terms,
            text_corroboration_floor=visual_text_corroboration_floor(inputs.text_model),
            strong_visual_floor=visual_strong_relevance_floor(inputs.image_model),
        )
    return result


def _ranks_from_ids(ids: Sequence[str]) -> dict[str, int]:
    return {asset_id: index for index, asset_id in enumerate(ids, 1)}


def _ranks_from_scores(scores: Mapping[str, float]) -> dict[str, int]:
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return {asset_id: index for index, (asset_id, _score) in enumerate(ranked, 1)}


def _route_rank_maps(
    *,
    tag_ids: Sequence[str],
    fulltext_result: FulltextRouteResult,
    text_scores: Mapping[str, float],
    visual_scores: Mapping[str, float],
    route_ids: Mapping[str, Sequence[str]] | None,
) -> dict[str, dict[str, int]]:
    if route_ids is not None:
        return {route: _ranks_from_ids(ids) for route, ids in route_ids.items()}
    return {
        "tag": _ranks_from_ids(tag_ids),
        "fulltext": _ranks_from_ids(fulltext_result.ids),
        "text": _ranks_from_scores(text_scores),
        "visual": _ranks_from_scores(visual_scores),
    }


def _resolve_ltr_params(inputs: RankingInputs) -> tuple[str, LtrParams | None]:
    mode = inputs.ranker_mode if inputs.ranker_mode is not None else retr_constants.DEFAULT_RANKER_MODE
    if mode != "ltr":
        return "rule", None
    params = inputs.ltr_params if inputs.ltr_params is not None else load_ltr_params()
    if params is None:
        return "rule", None
    return "ltr", params


def _weak_semantic_value(row: ScoringRow, evidence: AdmissionEvidence) -> float:
    text_sim = evidence.text_sim if evidence.text_sim is not None else 0.0
    if row.media_type == "audio":
        return text_sim
    visual_sim = evidence.visual_sim if evidence.visual_sim is not None else 0.0
    return max(text_sim, visual_sim)


def _weak_rows(
    scoring_rows: Mapping[str, ScoringRow],
    inputs: RankingInputs,
    evidence_map: Mapping[str, AdmissionEvidence],
) -> list[ScoringRow]:
    """零命中弱参考：排除否定阻断与已准入项，按独立弱门槛筛选并按语义接近度降序取最多 5 条。"""
    text_floor = weak_text_relevance_floor(inputs.text_model)
    audio_floor = weak_audio_text_relevance_floor(inputs.text_model)
    visual_floor = weak_visual_relevance_floor(inputs.image_model)
    candidates: list[tuple[float, str]] = []
    for asset_id, evidence in evidence_map.items():
        row = scoring_rows.get(asset_id)
        if row is None or evidence.admitted or evidence.negated:
            continue
        t_floor = audio_floor if row.media_type == "audio" else text_floor
        text_ok = evidence.text_sim is not None and evidence.text_sim >= t_floor
        visual_ok = (
            row.media_type != "audio" and evidence.visual_sim is not None and evidence.visual_sim >= visual_floor
        )
        if text_ok or visual_ok:
            candidates.append((-_weak_semantic_value(row, evidence), asset_id))
    candidates.sort()
    return [scoring_rows[asset_id] for _neg_score, asset_id in candidates[:WEAK_FALLBACK_MAX_ITEMS]]


def _select_scored(
    scoring_rows: Mapping[str, ScoringRow],
    tags_map: Mapping[str, list[str]],
    inputs: RankingInputs,
    ctx: ScoringContext,
    admitted_fused: Mapping[str, float],
    ltr_scores: Mapping[str, float],
    *,
    ltr_active: bool,
    explain: bool,
) -> tuple[list[tuple[float, ScoringRow]], dict[str, CandidateScore]]:
    if ltr_active:
        details: dict[str, CandidateScore] = {}
        if explain:
            _all, details = _score_fused(scoring_rows, tags_map, inputs.fused, ctx, explain=True)
        scored = [(ltr_scores.get(aid, 0.0), scoring_rows[aid]) for aid in admitted_fused if aid in scoring_rows]
        return scored, details
    if explain:
        all_scored, details = _score_fused(scoring_rows, tags_map, inputs.fused, ctx, explain=True)
        return [(score, row) for score, row in all_scored if row.asset_id in admitted_fused], details
    return _score_fused(scoring_rows, tags_map, admitted_fused, ctx, explain=False)


def _explain_ranking(
    scoring_rows: Mapping[str, ScoringRow],
    inputs: RankingInputs,
    *,
    admitted_fused: Mapping[str, float],
    evidence_map: Mapping[str, AdmissionEvidence],
    details: Mapping[str, CandidateScore],
    ordered: Sequence[ScoringRow],
    features_by_id: Mapping[str, list[float]],
    ltr_active: bool,
) -> dict[str, Any]:
    rank_maps = _route_rank_maps(
        tag_ids=inputs.tag_ids,
        fulltext_result=inputs.fulltext_result,
        text_scores=inputs.text_scores,
        visual_scores=inputs.visual_scores,
        route_ids=inputs.route_ids,
    )
    final_ranks = {row.asset_id: index for index, row in enumerate(ordered, 1)}
    relative_cutoff_ids = (
        set()
        if ltr_active
        else {
            asset_id
            for asset_id, evidence in evidence_map.items()
            if evidence.admitted and asset_id not in admitted_fused
        }
    )
    extra_fields = (
        {aid: {"ltr_features": feats, "ranker": "ltr"} for aid, feats in features_by_id.items()}
        if ltr_active
        else {aid: {"ranker": "rule"} for aid in scoring_rows}
    )
    diagnostics = build_ranking_diagnostics(
        query_norm=inputs.query_norm,
        terms=inputs.terms,
        scoring_rows=scoring_rows,
        fused=inputs.fused,
        route_ranks=rank_maps,
        admitted_ids=set(admitted_fused),
        evidence_map=evidence_map,
        details=details,
        final_ranks=final_ranks,
        relative_cutoff_ids=relative_cutoff_ids,
        extra_candidate_fields=extra_fields,
    )
    diagnostics["ranker"] = "ltr" if ltr_active else "rule"
    return diagnostics


def rank_query_candidates(
    conn: sqlite3.Connection,
    scoring_rows: Mapping[str, ScoringRow],
    tags_map: Mapping[str, list[str]],
    inputs: RankingInputs,
    *,
    explain: bool = False,
) -> tuple[list[ScoringRow], VectorPresence, dict[str, Any] | None, list[ScoringRow]]:
    presence = load_presence_for_assets(
        conn, list(scoring_rows), text_model=inputs.text_model, image_model=inputs.image_model
    )
    ctx = _scoring_context(conn, scoring_rows, tags_map, inputs, presence)
    rule_ev = _gate_evidence_map(scoring_rows, tags_map, inputs)
    mode, params = _resolve_ltr_params(inputs)
    ltr_active = mode == "ltr" and params is not None
    if ltr_active and params is not None:
        ltr_ctx = LtrEvalContext(
            view_scores=inputs.view_scores,
            bm25=ctx.bm25,
            presence=presence,
            text_unavailable=ctx.text_unavailable,
            visual_unavailable=ctx.visual_unavailable,
            terms_count=len(inputs.terms),
            direct_hit_ids=inputs.direct_hit_ids,
        )
        ev_map, ltr_scores, features_by_id = apply_ltr_to_evidence(scoring_rows, rule_ev, ltr_ctx, params)
    else:
        ev_map, ltr_scores, features_by_id = rule_ev, {}, {}
    admitted_fused = _admitted_fused(inputs, scoring_rows, ev_map, skip_relative_cutoff=ltr_active)
    scored, details = _select_scored(
        scoring_rows, tags_map, inputs, ctx, admitted_fused, ltr_scores, ltr_active=ltr_active, explain=explain
    )
    ordered = _order_rows(scored, inputs.sort, direct_hit_ids=inputs.direct_hit_ids)
    weak_rows = [] if ordered else _weak_rows(scoring_rows, inputs, ev_map)
    if not explain:
        return ordered, presence, None, weak_rows
    diagnostics = _explain_ranking(
        scoring_rows,
        inputs,
        admitted_fused=admitted_fused,
        evidence_map=ev_map,
        details=details,
        ordered=ordered,
        features_by_id=features_by_id,
        ltr_active=ltr_active,
    )
    return ordered, presence, diagnostics, weak_rows
