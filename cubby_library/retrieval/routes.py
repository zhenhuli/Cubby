"""标签路与全文路召回（docs/05 §3.1–3.2）。"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping, Sequence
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


def tag_route(
    candidates: Sequence[AssetRow],
    tags_map: Mapping[str, list[str]],
    query_norm: str,
    terms: Sequence[str],
    *,
    k: int = ROUTE_K,
) -> TagRouteResult:
    if not terms:
        return TagRouteResult((), {})
    scored: list[tuple[float, str, list[str], list[str]]] = []
    for row in candidates:
        matched_tags, matched_kw, score = _tag_match(
            tags_map.get(row.asset_id, []), row.extra_keywords, query_norm, terms
        )
        if matched_tags or matched_kw:
            scored.append((score, row.asset_id, matched_tags, matched_kw))
    scored.sort(key=lambda item: (-item[0], item[1]))
    ranked = scored[:k]
    details = {asset_id: (tags, keywords) for _, asset_id, tags, keywords in ranked}
    return TagRouteResult(tuple(item[1] for item in ranked), details)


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
    long_terms = [term for term in terms if len(term) >= 3]
    short_terms = [term for term in terms if len(term) < 3]
    ordered: list[str] = []
    bm25_raw: dict[str, float] = {}
    if long_terms:
        for asset_id, raw in fts_long_candidates(conn, long_terms, k):
            if asset_id in allowed:
                ordered.append(asset_id)
                bm25_raw[asset_id] = raw
    for term in short_terms:
        for asset_id in fts_short_candidates(conn, term, k):
            if asset_id in allowed:
                ordered.append(asset_id)
    details: dict[str, list[str]] = {}
    ranked: list[str] = []
    for asset_id in dedupe_preserve(ordered):
        text = _row_fulltext_text(allowed[asset_id], tags_map.get(asset_id, []))
        matched = [term for term in terms if term.lower() in text]
        if not matched:
            continue
        details[asset_id] = matched
        ranked.append(asset_id)
        if len(ranked) >= k:
            break
    return FulltextRouteResult(tuple(ranked), {asset_id: details[asset_id] for asset_id in ranked}, bm25_raw)
