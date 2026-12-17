"""检索服务（阶段 3：硬过滤、空查询列表、标签路 + 全文路 + RRF；语义路留待阶段 4）。"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from cubby_library.auth.principal import Principal
from cubby_library.config import Config
from cubby_library.errors import CubbyError
from cubby_library.services.asset_helpers import asset_to_dict
from cubby_library.services.vector_state import VectorStates
from cubby_library.storage.assets import AssetRow, list_assets_filtered, load_tags_map
from cubby_library.storage.db import connect, transaction
from cubby_library.storage.usage import record_usage
from cubby_library.validation import (
    dedupe_preserve,
    normalize_tags,
    normalize_text,
    validate_schema,
)

_ROUTE_K = 200
_RRF_K = 60
_TERM_SPLIT_RE = re.compile(r"[\s,，、;；]+")
_EMPTY_REASON: dict[str, Any] = {
    "routes": [],
    "tags": [],
    "keywords": [],
    "fulltext_terms": [],
    "exact": None,
}


def tokenize_query(query: str) -> list[str]:
    """规范化查询并按空白/常见标点切词。"""
    normalized = normalize_text(query)
    if not normalized:
        return []
    return dedupe_preserve([part for part in _TERM_SPLIT_RE.split(normalized) if part])


def _normalize_filters(payload: Mapping[str, Any]) -> dict[str, Any]:
    validate_schema("search_request.json", payload)
    raw_query = payload.get("query")
    query = normalize_text(str(raw_query)) if isinstance(raw_query, str) else ""
    return {
        "query": query,
        "media_type": payload.get("media_type"),
        "category": payload.get("category"),
        "tags": normalize_tags([str(item) for item in payload.get("tags", [])]),
        "exclude_tags": normalize_tags([str(item) for item in payload.get("exclude_tags", [])]),
        "status": payload.get("status", "active"),
        "owner": normalize_text(str(payload["owner"])) if "owner" in payload else None,
        "batch_id": normalize_text(str(payload["batch_id"])) if "batch_id" in payload else None,
        "duration_min": payload.get("duration_min"),
        "duration_max": payload.get("duration_max"),
        "limit": int(payload.get("limit", 20)),
        "offset": int(payload.get("offset", 0)),
        "sort": payload.get("sort", "relevance"),
    }


def _duration_of(row: AssetRow) -> float | None:
    raw = row.technical.get("duration")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)


def _duration_ok(row: AssetRow, minimum: float | None, maximum: float | None) -> bool:
    if minimum is None and maximum is None:
        return True
    duration = _duration_of(row)
    if duration is None:
        return False
    if minimum is not None and duration < minimum:
        return False
    return not (maximum is not None and duration > maximum)


def _tag_match(
    tags: list[str], keywords: list[str], query_norm: str, terms: list[str]
) -> tuple[list[str], list[str], float]:
    def matches(value: str) -> bool:
        return value in query_norm or any(term == value or term in value or value in term for term in terms)

    matched_tags = [tag for tag in tags if matches(tag)]
    matched_keywords = [keyword for keyword in keywords if matches(keyword)]
    if not matched_tags and not matched_keywords:
        return [], [], 0.0
    weight = len(matched_tags) * 1.0 + len(matched_keywords) * 0.5
    return matched_tags, matched_keywords, weight / max(1, len(terms))


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _fts_long_ids(conn: sqlite3.Connection, terms: list[str]) -> list[str]:
    expr = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
    sql = (
        "SELECT asset_id FROM assets_fts WHERE assets_fts MATCH ? "
        "ORDER BY bm25(assets_fts, 0.0, 1.5, 1.0, 1.2, 0.8, 0.7, 0.8) LIMIT ?"
    )
    try:
        rows = conn.execute(sql, (expr, _ROUTE_K)).fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "全文检索失败", hint="检查 FTS 索引状态") from exc
    return [str(row["asset_id"]) for row in rows]


def _fts_short_ids(conn: sqlite3.Connection, term: str) -> list[str]:
    pattern = f"%{_escape_like(term)}%"
    sql = (
        "SELECT DISTINCT asset_id FROM assets_fts WHERE caption LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\' "
        "OR extra_keywords LIKE ? ESCAPE '\\' OR attributes_text LIKE ? ESCAPE '\\' LIMIT ?"
    )
    try:
        rows = conn.execute(sql, (pattern, pattern, pattern, pattern, _ROUTE_K)).fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "短词全文检索失败", hint="检查 FTS 索引状态") from exc
    return [str(row["asset_id"]) for row in rows]


def _row_fulltext_text(row: AssetRow, tags: list[str]) -> str:
    parts = [
        row.caption,
        row.description,
        " ".join(tags),
        " ".join(row.extra_keywords),
        row.transcript,
        " ".join(str(value) for value in row.attributes.values() if value is not None),
    ]
    return " ".join(parts).lower()


def _exact_type(row: AssetRow, query_norm: str) -> str | None:
    caption = row.caption.lower()
    if caption == query_norm:
        return "caption"
    if query_norm and query_norm in caption:
        return "caption"
    if any(query_norm in keyword.lower() or keyword.lower() in query_norm for keyword in row.extra_keywords):
        return "extra_keywords"
    for value in row.attributes.values():
        if value is not None and query_norm in str(value).lower():
            return "attributes"
    return None


def _sort_rows(rows: list[AssetRow], sort: str, scores: Mapping[str, float]) -> list[AssetRow]:
    ordered = sorted(rows, key=lambda item: item.asset_id)
    if sort == "created_at_asc":
        return sorted(ordered, key=lambda item: item.created_at)
    if sort == "created_at_desc" or not scores:
        ordered.sort(key=lambda item: item.created_at, reverse=True)
        return ordered
    ordered.sort(key=lambda item: item.created_at, reverse=True)
    ordered.sort(key=lambda item: -scores.get(item.asset_id, 0.0))
    return ordered


class SearchService:
    """空查询列表与标签/全文两路检索（四路语义召回在阶段 4 接入）。"""

    def __init__(self, *, config: Config, db_path: Path, home: Path) -> None:
        self.config = config
        self.db_path = db_path
        self.vectors = VectorStates(home, config)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def _route_tag(
        self,
        candidates: list[AssetRow],
        tags_map: Mapping[str, list[str]],
        query_norm: str,
        terms: list[str],
    ) -> tuple[list[str], dict[str, tuple[list[str], list[str]]]]:
        scored: list[tuple[float, str, list[str], list[str]]] = []
        for row in candidates:
            matched_tags, matched_kw, score = _tag_match(
                tags_map.get(row.asset_id, []), row.extra_keywords, query_norm, terms
            )
            if matched_tags or matched_kw:
                scored.append((score, row.asset_id, matched_tags, matched_kw))
        scored.sort(key=lambda item: (-item[0], item[1]))
        ranked = scored[:_ROUTE_K]
        details = {asset_id: (tags, keywords) for _, asset_id, tags, keywords in ranked}
        return [item[1] for item in ranked], details

    def _route_fulltext(
        self,
        conn: sqlite3.Connection,
        candidates: list[AssetRow],
        tags_map: Mapping[str, list[str]],
        terms: list[str],
    ) -> tuple[list[str], dict[str, list[str]]]:
        allowed = {row.asset_id: row for row in candidates}
        long_terms = [term for term in terms if len(term) >= 3]
        short_terms = [term for term in terms if len(term) < 3]
        ordered_ids: list[str] = []
        if long_terms:
            ordered_ids.extend(asset_id for asset_id in _fts_long_ids(conn, long_terms) if asset_id in allowed)
        for term in short_terms:
            ordered_ids.extend(asset_id for asset_id in _fts_short_ids(conn, term) if asset_id in allowed)
        details: dict[str, list[str]] = {}
        scored: list[tuple[int, int, str]] = []
        for index, asset_id in enumerate(dedupe_preserve(ordered_ids)):
            text = _row_fulltext_text(allowed[asset_id], tags_map.get(asset_id, []))
            matched = [term for term in terms if term.lower() in text]
            if matched:
                details[asset_id] = matched
                scored.append((-len(matched), index, asset_id))
        scored.sort()
        ranked = [item[2] for item in scored[:_ROUTE_K]]
        return ranked, {asset_id: details[asset_id] for asset_id in ranked}

    def _build_reason(
        self,
        row: AssetRow,
        query_norm: str,
        tag_details: Mapping[str, tuple[list[str], list[str]]],
        fulltext_details: Mapping[str, list[str]],
    ) -> dict[str, Any]:
        routes: list[str] = []
        tags: list[str] = []
        keywords: list[str] = []
        if row.asset_id in tag_details:
            routes.append("tag")
            tags, keywords = tag_details[row.asset_id]
        terms: list[str] = []
        if row.asset_id in fulltext_details:
            routes.append("fulltext")
            terms = fulltext_details[row.asset_id]
        return {
            "routes": routes,
            "tags": tags,
            "keywords": keywords,
            "fulltext_terms": terms,
            "exact": _exact_type(row, query_norm),
        }

    def _search_with_query(
        self,
        conn: sqlite3.Connection,
        candidates: list[AssetRow],
        tags_map: Mapping[str, list[str]],
        filters: Mapping[str, Any],
        terms: list[str],
    ) -> tuple[list[dict[str, Any]], int, list[str]]:
        query_norm = str(filters["query"])
        tag_ids, tag_details = self._route_tag(candidates, tags_map, query_norm, terms)
        fulltext_ids, fulltext_details = (
            self._route_fulltext(conn, candidates, tags_map, terms) if candidates else ([], {})
        )
        scores: dict[str, float] = {}
        for ranked in (tag_ids, fulltext_ids):
            for index, asset_id in enumerate(ranked):
                scores[asset_id] = scores.get(asset_id, 0.0) + 1.0 / (_RRF_K + index + 1)
        by_id = {row.asset_id: row for row in candidates}
        matched = [by_id[asset_id] for asset_id in scores if asset_id in by_id]
        ordered = _sort_rows(matched, str(filters["sort"]), scores)
        page = ordered[filters["offset"] : filters["offset"] + filters["limit"]]
        items = [self._search_item(row, tags_map, query_norm, tag_details, fulltext_details) for row in page]
        return items, len(ordered), self.vectors.search_notes()

    def _search_item(
        self,
        row: AssetRow,
        tags_map: Mapping[str, list[str]],
        query_norm: str,
        tag_details: Mapping[str, tuple[list[str], list[str]]],
        fulltext_details: Mapping[str, list[str]],
    ) -> dict[str, Any]:
        item = asset_to_dict(row, tags_map.get(row.asset_id, []), self.vectors.status_for(row.media_type))
        item["match_reason"] = self._build_reason(row, query_norm, tag_details, fulltext_details)
        return item

    def _hint(self, total: int, notes: list[str]) -> str:
        if total == 0:
            if notes:
                return (
                    "未命中：已使用标签与全文检索；向量模型不可用，补齐后可启用语义检索"
                    "（cubby models pull），可放宽过滤条件重试"
                )
            return "未找到匹配资产：可检查查询词或放宽过滤条件后重试"
        if notes:
            return "已使用标签与全文检索；向量模型当前不可用，补齐模型后可用语义检索（cubby models pull）"
        return ""

    def search(self, principal: Principal, payload: Mapping[str, Any]) -> dict[str, Any]:
        filters = _normalize_filters(payload)
        with self._connection() as conn:
            rows = list_assets_filtered(
                conn,
                status=str(filters["status"]),
                media_type=filters["media_type"],
                category=filters["category"],
                owner=filters["owner"],
                batch_id=filters["batch_id"],
                include_tags=list(filters["tags"]),
                exclude_tags=list(filters["exclude_tags"]),
            )
            rows = [row for row in rows if _duration_ok(row, filters["duration_min"], filters["duration_max"])]
            tags_map = load_tags_map(conn)
            if not filters["query"]:
                result = self._list_result(rows, tags_map, filters)
            else:
                terms = tokenize_query(str(filters["query"]))
                items, total, notes = self._search_with_query(conn, rows, tags_map, filters, terms)
                result = {
                    "items": items,
                    "total": total,
                    "limit": filters["limit"],
                    "offset": filters["offset"],
                    "notes": notes,
                    "zero_hit": total == 0,
                    "hint": self._hint(total, notes),
                }
            with transaction(conn):
                record_usage(
                    conn,
                    "search",
                    query=str(filters["query"]) or None,
                    actor=principal.actor,
                    meta={"total": result["total"], "empty_query": not bool(filters["query"])},
                )
        return result

    def _list_result(
        self,
        rows: list[AssetRow],
        tags_map: Mapping[str, list[str]],
        filters: Mapping[str, Any],
    ) -> dict[str, Any]:
        ordered = _sort_rows(rows, str(filters["sort"]), {})
        page = ordered[filters["offset"] : filters["offset"] + filters["limit"]]
        items: list[dict[str, Any]] = []
        for row in page:
            item = asset_to_dict(row, tags_map.get(row.asset_id, []), self.vectors.status_for(row.media_type))
            item["match_reason"] = dict(_EMPTY_REASON)
            items.append(item)
        total = len(ordered)
        return {
            "items": items,
            "total": total,
            "limit": filters["limit"],
            "offset": filters["offset"],
            "notes": [],
            "zero_hit": total == 0,
            "hint": self._hint(total, []),
        }
