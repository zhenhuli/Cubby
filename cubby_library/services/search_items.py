"""检索分页项与 match_reason 构造（docs/05 §3.6，D-098）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from cubby_library.retrieval.features import clamp01, exact_match_score
from cubby_library.retrieval.routes import (
    FulltextRouteResult,
    TagRouteResult,
    fulltext_match_terms,
    tag_match_details,
)
from cubby_library.services.asset_helpers import asset_to_dict
from cubby_library.services.search_hints import (
    build_search_hint,
    empty_stage_counts,
    has_explicit_filter,
    resolve_zero_hit_stage,
)
from cubby_library.storage.assets import AssetRow, ScoringRow, load_assets_by_ids
from cubby_library.storage.embeddings import VectorPresence

StatusFn = Callable[[AssetRow, VectorPresence], dict[str, str]]


@dataclass(frozen=True)
class PageContext:
    query_norm: str
    terms: list[str]
    tag_ids: Sequence[str]
    fulltext_result: FulltextRouteResult
    text_scores: Mapping[str, float]
    visual_scores: Mapping[str, float]
    text_ids: Sequence[str]
    visual_ids: Sequence[str]
    direct_hit_ids: frozenset[str]
    variant_terms: tuple[str, ...] = ()


def _source_filename(row: AssetRow) -> str:
    raw = row.technical.get("source_filename")
    return str(raw) if raw is not None else ""


def _route_sets(ctx: PageContext) -> dict[str, set[str]]:
    return {
        "tag": set(ctx.tag_ids),
        "fulltext": set(ctx.fulltext_result.ids),
        "text": set(ctx.text_ids),
        "visual": set(ctx.visual_ids),
    }


def _build_reason(
    row: AssetRow,
    ctx: PageContext,
    tag_result: TagRouteResult,
    fulltext_result: FulltextRouteResult,
    route_sets: Mapping[str, set[str]],
) -> dict[str, Any]:
    asset_id = row.asset_id
    routes = [name for name in ("tag", "fulltext", "text", "visual") if asset_id in route_sets.get(name, set())]
    tags, keywords = tag_result.details.get(asset_id, ([], []))
    terms = fulltext_result.details.get(asset_id, [])
    text_sim = round(clamp01(ctx.text_scores[asset_id]), 6) if asset_id in ctx.text_scores else None
    visual_sim = round(clamp01(ctx.visual_scores[asset_id]), 6) if asset_id in ctx.visual_scores else None
    if asset_id in ctx.direct_hit_ids:
        exact: str | None = "asset_id"
    else:
        exact = exact_match_score(
            row.caption, row.extra_keywords, row.attributes, ctx.query_norm, _source_filename(row)
        )[1]
    return {
        "routes": routes,
        "tags": tags,
        "keywords": keywords,
        "fulltext_terms": terms,
        "text_sim": text_sim,
        "visual_sim": visual_sim,
        "exact": exact,
    }


def _page_route_details(
    page: Sequence[AssetRow],
    tags_map: Mapping[str, list[str]],
    ctx: PageContext,
) -> tuple[TagRouteResult, FulltextRouteResult]:
    """仅为最终分页项重建标签/全文命中解释，不为全部融合候选重复匹配。"""
    tag_id_set = set(ctx.tag_ids)
    fulltext_id_set = set(ctx.fulltext_result.ids)
    tag_details: dict[str, tuple[list[str], list[str]]] = {}
    fulltext_details: dict[str, list[str]] = {}
    explain_terms = list(dict.fromkeys([*ctx.terms, *ctx.variant_terms]))
    for row in page:
        tags = tags_map.get(row.asset_id, [])
        if row.asset_id in tag_id_set:
            matched_tags, matched_keywords = tag_match_details(tags, row.extra_keywords, ctx.query_norm, explain_terms)
            if matched_tags or matched_keywords:
                tag_details[row.asset_id] = (matched_tags, matched_keywords)
        if row.asset_id in fulltext_id_set:
            matched_terms = fulltext_match_terms(row, tags, explain_terms)
            if matched_terms:
                fulltext_details[row.asset_id] = matched_terms
    return (
        TagRouteResult(tuple(ctx.tag_ids), tag_details),
        FulltextRouteResult(ctx.fulltext_result.ids, fulltext_details, ctx.fulltext_result.bm25_raw),
    )


def _items_for_rows(
    conn: sqlite3.Connection,
    rows: Sequence[ScoringRow],
    tags_map: Mapping[str, list[str]],
    ctx: PageContext,
    presence: VectorPresence,
    status_fn: StatusFn,
) -> list[dict[str, Any]]:
    if not rows:
        return []
    rows_map = load_assets_by_ids(conn, [row.asset_id for row in rows])
    page = [rows_map[row.asset_id] for row in rows if row.asset_id in rows_map]
    tag_result, fulltext_page_result = _page_route_details(page, tags_map, ctx)
    route_sets = _route_sets(ctx)
    items: list[dict[str, Any]] = []
    for row in page:
        item = asset_to_dict(row, tags_map.get(row.asset_id, []), status_fn(row, presence))
        item["match_reason"] = _build_reason(row, ctx, tag_result, fulltext_page_result, route_sets)
        items.append(item)
    return items


def build_query_page(
    conn: sqlite3.Connection,
    ordered: Sequence[ScoringRow],
    weak_rows: Sequence[ScoringRow],
    presence: VectorPresence,
    tags_map: Mapping[str, list[str]],
    ctx: PageContext,
    offset: int,
    limit: int,
    status_fn: StatusFn,
) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]]]:
    page_scores = ordered[offset : offset + limit]
    items = _items_for_rows(conn, page_scores, tags_map, ctx, presence, status_fn)
    weak_items = [] if ordered else _items_for_rows(conn, weak_rows, tags_map, ctx, presence, status_fn)
    return items, len(ordered), weak_items


def build_list_result(
    page: list[AssetRow],
    tags_map: Mapping[str, list[str]],
    filters: Mapping[str, Any],
    presence: VectorPresence,
    total: int,
    status_fn: StatusFn,
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for row in page:
        item = asset_to_dict(row, tags_map.get(row.asset_id, []), status_fn(row, presence))
        item["match_reason"] = {
            "routes": [],
            "tags": [],
            "keywords": [],
            "fulltext_terms": [],
            "text_sim": None,
            "visual_sim": None,
            "exact": None,
        }
        items.append(item)
    zero_hit_stage = resolve_zero_hit_stage(total, total, [], 0)
    return {
        "items": items,
        "total": total,
        "limit": filters["limit"],
        "offset": filters["offset"],
        "notes": [],
        "zero_hit": total == 0,
        "hint": build_search_hint(
            total=total,
            zero_hit_stage=zero_hit_stage,
            notes=[],
            has_explicit_filter=has_explicit_filter(filters),
        ),
        "weak_items": [],
        "zero_hit_stage": zero_hit_stage,
        "stage_counts": empty_stage_counts(total),
    }
