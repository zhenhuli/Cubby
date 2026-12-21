"""查询检索的候选准入、特征拼装与重排（docs/05 §3.4–3.5）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from cubby_library.retrieval.features import (
    FeatureInput,
    fulltext_coverage,
    score_candidate,
    visual_semantic_gain,
)
from cubby_library.retrieval.gate import admitted_asset_ids, text_relevance_floor, visual_relevance_floor
from cubby_library.retrieval.routes import FulltextRouteResult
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


def _fulltext_coverage(row: ScoringRow, tags: Sequence[str], terms: Sequence[str]) -> float:
    return fulltext_coverage(
        caption=row.caption,
        description=row.description,
        tags=tags,
        extra_keywords=row.extra_keywords,
        transcript=row.transcript,
        attributes=row.attributes,
        terms=terms,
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
        # 只命中长查询里的少量词（如空格分隔出的 vlog）不应拿满额全文加分，按覆盖率平方衰减。
        coverage = _fulltext_coverage(row, tags_map.get(asset_id, []), terms)
        result[asset_id] = norm * coverage * coverage
    return result


def _feature_input(row: ScoringRow, tags: Sequence[str], ctx: ScoringContext) -> FeatureInput:
    has_text, has_image, _text_failed, _image_failed = ctx.presence.flags(row.asset_id)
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
    )


def _scoring_context(
    conn: sqlite3.Connection,
    scoring_rows: Mapping[str, ScoringRow],
    tags_map: Mapping[str, list[str]],
    *,
    query_norm: str,
    terms: Sequence[str],
    fulltext_result: FulltextRouteResult,
    text_scores: Mapping[str, float],
    visual_scores: Mapping[str, float],
    notes: Sequence[str],
    presence: VectorPresence,
    image_model: str,
) -> ScoringContext:
    usage_counts = count_usage_by_asset(conn)
    return ScoringContext(
        query_norm=query_norm,
        terms=terms,
        bm25=bm25_normalized(fulltext_result, scoring_rows, tags_map, terms),
        text_scores=text_scores,
        visual_scores=visual_scores,
        usage_counts=usage_counts,
        max_usage=max(usage_counts.values(), default=0),
        now=datetime.now(UTC),
        text_unavailable="vector: unavailable" in notes,
        visual_unavailable="visual: unavailable" in notes,
        presence=presence,
        visual_gain=visual_semantic_gain(image_model),
    )


def _score_fused(
    scoring_rows: Mapping[str, ScoringRow],
    tags_map: Mapping[str, list[str]],
    fused: Mapping[str, float],
    ctx: ScoringContext,
) -> list[tuple[float, ScoringRow]]:
    scored: list[tuple[float, ScoringRow]] = []
    for asset_id in fused:
        row = scoring_rows.get(asset_id)
        if row is None:
            continue
        data = _feature_input(row, tags_map.get(asset_id, []), ctx)
        scored.append((score_candidate(data), row))
    return scored


def _order_rows(scored: Sequence[tuple[float, ScoringRow]], sort: str) -> list[ScoringRow]:
    rows = [row for _, row in scored]
    by_id = sorted(rows, key=lambda item: item.asset_id)
    if sort == "created_at_asc":
        return sorted(by_id, key=lambda item: item.created_at)
    if sort == "created_at_desc":
        return sorted(by_id, key=lambda item: item.created_at, reverse=True)
    score_map = {row.asset_id: score for score, row in scored}
    by_time = sorted(by_id, key=lambda item: item.created_at, reverse=True)
    by_time.sort(key=lambda item: -score_map.get(item.asset_id, 0.0))
    return by_time


def _admitted_fused(
    conn: sqlite3.Connection,
    scoring_rows: Mapping[str, ScoringRow],
    fused: Mapping[str, float],
    *,
    query_norm: str,
    terms: Sequence[str],
    tags_map: Mapping[str, list[str]],
    tag_ids: Sequence[str],
    fulltext_result: FulltextRouteResult,
    text_scores: Mapping[str, float],
    visual_scores: Mapping[str, float],
    text_model: str,
    image_model: str,
) -> tuple[dict[str, float], VectorPresence]:
    presence = load_presence_for_assets(conn, list(scoring_rows), text_model=text_model, image_model=image_model)
    admitted = admitted_asset_ids(
        list(scoring_rows.values()),
        query_norm=query_norm,
        terms=terms,
        tags_map=tags_map,
        tag_ids=tag_ids,
        fulltext_ids=fulltext_result.ids,
        text_scores=text_scores,
        visual_scores=visual_scores,
        text_floor=text_relevance_floor(text_model),
        visual_floor=visual_relevance_floor(image_model),
    )
    return {asset_id: score for asset_id, score in fused.items() if asset_id in admitted}, presence


def rank_query_candidates(
    conn: sqlite3.Connection,
    scoring_rows: Mapping[str, ScoringRow],
    tags_map: Mapping[str, list[str]],
    *,
    query_norm: str,
    terms: Sequence[str],
    sort: str,
    fused: Mapping[str, float],
    tag_ids: Sequence[str],
    fulltext_result: FulltextRouteResult,
    text_scores: Mapping[str, float],
    visual_scores: Mapping[str, float],
    notes: Sequence[str],
    text_model: str,
    image_model: str,
) -> tuple[list[ScoringRow], VectorPresence]:
    admitted_fused, presence = _admitted_fused(
        conn,
        scoring_rows,
        fused,
        query_norm=query_norm,
        terms=terms,
        tags_map=tags_map,
        tag_ids=tag_ids,
        fulltext_result=fulltext_result,
        text_scores=text_scores,
        visual_scores=visual_scores,
        text_model=text_model,
        image_model=image_model,
    )
    ctx = _scoring_context(
        conn,
        scoring_rows,
        tags_map,
        query_norm=query_norm,
        terms=terms,
        fulltext_result=fulltext_result,
        text_scores=text_scores,
        visual_scores=visual_scores,
        notes=notes,
        presence=presence,
        image_model=image_model,
    )
    scored = _score_fused(scoring_rows, tags_map, admitted_fused, ctx)
    return _order_rows(scored, sort), presence
