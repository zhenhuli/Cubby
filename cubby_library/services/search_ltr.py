"""LTR 候选特征组装与准入映射（D-100）：把纯模型 ltr.py 与检索证据 AdmissionEvidence 衔接。"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace

from cubby_library.embedding.views import TEXT_VIEWS
from cubby_library.retrieval.gate import AdmissionEvidence
from cubby_library.retrieval.ltr import LtrParams, extract_ltr_features
from cubby_library.storage.assets import ScoringRow
from cubby_library.storage.embeddings import VectorPresence


@dataclass(frozen=True)
class LtrEvalContext:
    view_scores: Mapping[str, Mapping[str, float]]
    bm25: Mapping[str, float]
    presence: VectorPresence
    text_unavailable: bool
    visual_unavailable: bool
    terms_count: int
    direct_hit_ids: Collection[str]


def ordered_view_keys(view_scores: Mapping[str, Mapping[str, float]]) -> list[str]:
    """按 TEXT_VIEWS 固定顺序返回已提供的视图键（未知视图键按字典序排在末尾）。"""
    known = [view for view in TEXT_VIEWS if view in view_scores]
    extra = sorted(key for key in view_scores if key not in TEXT_VIEWS)
    return [*known, *extra]


def ltr_features_for_candidate(
    row: ScoringRow,
    evidence: AdmissionEvidence,
    ctx: LtrEvalContext,
) -> tuple[float, ...]:
    view_keys = ordered_view_keys(ctx.view_scores)
    per_matrix = [ctx.view_scores[key].get(row.asset_id, 0.0) for key in view_keys] if view_keys else None
    has_text, has_image, _tf, _if = ctx.presence.flags(row.asset_id)
    text_missing = ctx.text_unavailable or not has_text
    visual_missing = ctx.visual_unavailable or row.media_type == "audio" or not has_image
    return extract_ltr_features(
        text_sim=evidence.text_sim,
        view_scores_per_matrix=per_matrix,
        visual_sim=evidence.visual_sim,
        tag_cov=evidence.tag_coverage,
        fulltext_cov=evidence.fulltext_coverage,
        bm25_norm=ctx.bm25.get(row.asset_id),
        field_exact=evidence.field_exact,
        tag_route_hit=evidence.tag_route_hit,
        fulltext_route_hit=evidence.fulltext_route_hit,
        text_missing=text_missing,
        visual_missing=visual_missing,
        is_audio=row.media_type == "audio",
        terms_count=ctx.terms_count,
    )


def decide_ltr_evidence(
    evidence: AdmissionEvidence,
    *,
    direct_hit: bool,
    score: float,
    tau: float,
) -> AdmissionEvidence:
    """保留否定阻断、direct_hit 与 field_exact 规则直通，其余按 score >= tau 准入。"""
    if evidence.negated:
        return replace(evidence, admitted=False, matched_by=None, ltr_score=None)
    if direct_hit or evidence.field_exact >= evidence.lexical_floor:
        return replace(evidence, admitted=True, matched_by="field_exact", ltr_score=score)
    allowed = score >= tau
    return replace(evidence, admitted=allowed, matched_by="ltr" if allowed else None, ltr_score=score)


def apply_ltr_to_evidence(
    scoring_rows: Mapping[str, ScoringRow],
    rule_evidence: Mapping[str, AdmissionEvidence],
    ctx: LtrEvalContext,
    params: LtrParams,
) -> tuple[dict[str, AdmissionEvidence], dict[str, float], dict[str, list[float]]]:
    """批量计算全部融合候选的 LTR 分数、特征列表与最终准入证据（单次遍历、无重复规则计算）。"""
    ev_map: dict[str, AdmissionEvidence] = {}
    scores: dict[str, float] = {}
    features_map: dict[str, list[float]] = {}
    for asset_id, row in scoring_rows.items():
        rule_ev = rule_evidence.get(asset_id)
        if rule_ev is None:
            continue
        feats = ltr_features_for_candidate(row, rule_ev, ctx)
        score = params.score(feats)
        scores[asset_id] = score
        features_map[asset_id] = list(feats)
        ev_map[asset_id] = decide_ltr_evidence(
            rule_ev,
            direct_hit=asset_id in ctx.direct_hit_ids,
            score=score,
            tau=params.tau,
        )
    return ev_map, scores, features_map
