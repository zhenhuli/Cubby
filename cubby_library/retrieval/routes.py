"""标签路与全文路召回（docs/05 §3.1–3.2）。"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from cubby_library.retrieval.constants import KEYWORD_WEIGHT, ROUTE_K, TAG_WEIGHT
from cubby_library.storage.assets import AssetRow
from cubby_library.storage.search import fts_long_candidates, fts_short_candidates
from cubby_library.validation import dedupe_preserve, normalize_text

_TERM_SPLIT_RE = re.compile(r"[\s,，、;；]+")


@dataclass(frozen=True)
class TagRouteResult:
    ids: tuple[str, ...]
    details: dict[str, tuple[list[str], list[str]]]


@dataclass(frozen=True)
class FulltextRouteResult:
    ids: tuple[str, ...]
    details: dict[str, list[str]]
    bm25_raw: dict[str, float]


def tokenize_query(query: str) -> list[str]:
    """规范化查询并按空白/常见标点切词。"""
    normalized = normalize_text(query)
    if not normalized:
        return []
    return dedupe_preserve([part for part in _TERM_SPLIT_RE.split(normalized) if part])


def _tag_match(
    tags: Sequence[str],
    keywords: Sequence[str],
    query_norm: str,
    terms: Sequence[str],
) -> tuple[list[str], list[str], float]:
    def matches(value: str) -> bool:
        return value in query_norm or any(term == value or term in value or value in term for term in terms)

    matched_tags = [tag for tag in tags if matches(tag)]
    matched_keywords = [keyword for keyword in keywords if matches(keyword)]
    if not matched_tags and not matched_keywords:
        return [], [], 0.0
    weight = len(matched_tags) * TAG_WEIGHT + len(matched_keywords) * KEYWORD_WEIGHT
    return matched_tags, matched_keywords, weight / max(1, len(terms))


def tag_route_raw(
    candidates: Sequence[tuple[str, Sequence[str]]],
    tags_map: Mapping[str, list[str]],
    query_norm: str,
    terms: Sequence[str],
    *,
    k: int = ROUTE_K,
) -> TagRouteResult:
    """标签路：候选为 (asset_id, extra_keywords) 轻量列表，避免装载全字段。"""
    if not terms:
        return TagRouteResult((), {})
    scored: list[tuple[float, str, list[str], list[str]]] = []
    for asset_id, extra_keywords in candidates:
        matched_tags, matched_kw, score = _tag_match(tags_map.get(asset_id, []), extra_keywords, query_norm, terms)
        if matched_tags or matched_kw:
            scored.append((score, asset_id, matched_tags, matched_kw))
    scored.sort(key=lambda item: (-item[0], item[1]))
    ranked = scored[:k]
    details = {asset_id: (tags, keywords) for _, asset_id, tags, keywords in ranked}
    return TagRouteResult(tuple(item[1] for item in ranked), details)


def tag_route(
    candidates: Sequence[AssetRow],
    tags_map: Mapping[str, list[str]],
    query_norm: str,
    terms: Sequence[str],
    *,
    k: int = ROUTE_K,
) -> TagRouteResult:
    pairs = [(row.asset_id, row.extra_keywords) for row in candidates]
    return tag_route_raw(pairs, tags_map, query_norm, terms, k=k)


def tag_route_for_ids(
    ranked_ids: Sequence[str],
    rows_by_id: Mapping[str, AssetRow],
    tags_map: Mapping[str, list[str]],
    query_norm: str,
    terms: Sequence[str],
) -> TagRouteResult:
    """SQL 已产出 Top K 排序；只为这些资产重建命中标签/关键词明细。"""
    if not terms:
        return TagRouteResult((), {})
    ids: list[str] = []
    details: dict[str, tuple[list[str], list[str]]] = {}
    for asset_id in ranked_ids:
        row = rows_by_id.get(asset_id)
        if row is None:
            continue
        matched_tags, matched_kw, _score = _tag_match(tags_map.get(asset_id, []), row.extra_keywords, query_norm, terms)
        if matched_tags or matched_kw:
            ids.append(asset_id)
            details[asset_id] = (matched_tags, matched_kw)
    return TagRouteResult(tuple(ids), details)


def _row_fulltext_text(row: AssetRow, tags: Sequence[str]) -> str:
    parts = [
        row.caption,
        row.description,
        " ".join(tags),
        " ".join(row.extra_keywords),
        row.transcript,
        " ".join(str(value) for value in row.attributes.values() if value is not None),
    ]
    return " ".join(parts).lower()


def _fulltext_candidates(
    conn: sqlite3.Connection,
    allowed_ids: set[str],
    terms: Sequence[str],
    k: int,
) -> tuple[list[str], dict[str, float]]:
    long_terms = [term for term in terms if len(term) >= 3]
    short_terms = [term for term in terms if len(term) < 3]
    ordered: list[str] = []
    bm25_raw: dict[str, float] = {}
    if long_terms:
        for asset_id, raw in fts_long_candidates(conn, long_terms, k):
            if asset_id in allowed_ids:
                ordered.append(asset_id)
                bm25_raw[asset_id] = raw
    for term in short_terms:
        for asset_id in fts_short_candidates(conn, term, k):
            if asset_id in allowed_ids:
                ordered.append(asset_id)
    return dedupe_preserve(ordered), bm25_raw


def _rank_fulltext(
    conn: sqlite3.Connection,
    allowed_ids: set[str],
    terms: Sequence[str],
    load_bundle: Callable[[list[str]], tuple[Mapping[str, AssetRow], Mapping[str, list[str]]]],
    k: int,
) -> FulltextRouteResult:
    if not allowed_ids or not terms:
        return FulltextRouteResult((), {}, {})
    ordered, bm25_raw = _fulltext_candidates(conn, allowed_ids, terms, k)
    rows_map, tags_map = load_bundle(ordered)
    details: dict[str, list[str]] = {}
    ranked: list[str] = []
    for asset_id in ordered:
        row = rows_map.get(asset_id)
        if row is None:
            continue
        text = _row_fulltext_text(row, tags_map.get(asset_id, []))
        matched = [term for term in terms if term.lower() in text]
        if not matched:
            continue
        details[asset_id] = matched
        ranked.append(asset_id)
        if len(ranked) >= k:
            break
    return FulltextRouteResult(tuple(ranked), {asset_id: details[asset_id] for asset_id in ranked}, bm25_raw)


def fulltext_route(
    conn: sqlite3.Connection,
    candidates: Sequence[AssetRow],
    tags_map: Mapping[str, list[str]],
    terms: Sequence[str],
    *,
    k: int = ROUTE_K,
) -> FulltextRouteResult:
    """长词走 FTS5 BM25，短词走 LIKE 降级并按候选过滤合并。"""
    if not candidates or not terms:
        return FulltextRouteResult((), {}, {})
    allowed = {row.asset_id: row for row in candidates}

    def bundle(ids: list[str]) -> tuple[Mapping[str, AssetRow], Mapping[str, list[str]]]:
        subset = {asset_id: allowed[asset_id] for asset_id in ids if asset_id in allowed}
        return subset, tags_map

    return _rank_fulltext(conn, set(allowed), terms, bundle, k)


def fulltext_route_lazy(
    conn: sqlite3.Connection,
    allowed_ids: set[str],
    terms: Sequence[str],
    load_bundle: Callable[[list[str]], tuple[Mapping[str, AssetRow], Mapping[str, list[str]]]],
    *,
    k: int = ROUTE_K,
) -> FulltextRouteResult:
    """仅供检索服务使用：按 FTS 候选按需加载少量资产行与标签。"""
    return _rank_fulltext(conn, allowed_ids, terms, load_bundle, k)
