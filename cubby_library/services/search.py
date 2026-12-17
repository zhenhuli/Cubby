"""检索服务：硬过滤、四路召回、RRF 融合与重排（docs/05 §3）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from cubby_library.auth.principal import Principal
from cubby_library.config import Config
from cubby_library.embedding.provider import VectorStates, image_model_name, text_model_name
from cubby_library.embedding.worker import VectorRuntime
from cubby_library.retrieval.constants import KEYWORD_WEIGHT, ROUTE_K, TAG_WEIGHT
from cubby_library.retrieval.features import FeatureInput, clamp01, exact_match_score, score_candidate
from cubby_library.retrieval.routes import (
    FulltextRouteResult,
    TagRouteResult,
    fulltext_route_lazy,
    tag_route_for_ids,
    tokenize_query,
)
from cubby_library.retrieval.rrf import rrf_fuse
from cubby_library.services.asset_helpers import asset_to_dict
from cubby_library.storage.assets import (
    AssetRow,
    count_assets_filtered,
    list_assets_page,
    list_candidate_ids,
    load_assets_by_ids,
    load_tags_for_assets,
    rank_tag_matches,
)
from cubby_library.storage.db import connect, transaction
from cubby_library.storage.embeddings import VectorPresence, load_presence_for_assets
from cubby_library.storage.usage import count_usage_by_asset, record_usage
from cubby_library.validation import normalize_tags, normalize_text, validate_schema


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


def _bm25_normalized(fulltext: FulltextRouteResult) -> dict[str, float]:
    values = {asset_id: fulltext.bm25_raw[asset_id] for asset_id in fulltext.ids if asset_id in fulltext.bm25_raw}
    if not values:
        return {}
    low = min(values.values())
    high = max(values.values())
    if high - low <= 1e-12:
        return {asset_id: 1.0 for asset_id in values}
    return {asset_id: (value - low) / (high - low) for asset_id, value in values.items()}


class SearchService:
    """检索主链路：硬过滤 → 四路召回 → RRF → 特征重排与降级解释。"""

    def __init__(
        self,
        *,
        config: Config,
        db_path: Path,
        home: Path,
        runtime: VectorRuntime,
    ) -> None:
        self.config = config
        self.db_path = db_path
        self.home = home
        self.runtime = runtime
        self.provider = runtime.provider
        self.cache = runtime.cache
        self.vectors = VectorStates(home, config, provider=self.provider)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def _page_presence(self, conn: sqlite3.Connection, rows: Sequence[AssetRow]) -> VectorPresence:
        return load_presence_for_assets(
            conn,
            [row.asset_id for row in rows],
            text_model=text_model_name(self.config),
            image_model=image_model_name(self.config),
        )

    def _item_status(self, row: AssetRow, presence: VectorPresence) -> dict[str, str]:
        has_text, has_image, text_failed, image_failed = presence.flags(row.asset_id)
        return self.vectors.status_for(
            row.media_type,
            has_text=has_text,
            has_image=has_image,
            text_failed=text_failed,
            image_failed=image_failed,
        )

    def _semantic_route(
        self, conn: sqlite3.Connection, kind: str, query: str, allowed: set[str]
    ) -> tuple[list[str], dict[str, float], bool]:
        """返回 (ids, scores, degraded)；模型不可用/未生成向量时为空，查询编码失败时降级。"""
        encoder = self.provider.text_encoder() if kind == "text" else self.provider.image_encoder()
        if encoder is None or not allowed:
            return [], {}, False
        try:
            matrix = encoder.encode_texts([query])
            if matrix.shape[0] < 1:
                raise ValueError("查询编码为空")
            query_vector = np.asarray(matrix[0], dtype=np.float32)
        except Exception:
            return [], {}, True
        loaded = self.cache.load(conn, kind, encoder.model_name)
        ranked = loaded.top_k(query_vector, allowed, ROUTE_K)
        return [item[0] for item in ranked], {item[0]: item[1] for item in ranked}, False

    def _notes_after_routes(self, base_notes: list[str], text_degraded: bool, visual_degraded: bool) -> list[str]:
        notes = list(base_notes)
        if text_degraded and "vector: unavailable" not in notes:
            notes.append("vector: unavailable")
        if visual_degraded and "visual: unavailable" not in notes:
            notes.append("visual: unavailable")
        return notes

    def _feature_input(
        self,
        row: AssetRow,
        tags: Sequence[str],
        query_norm: str,
        terms: Sequence[str],
        *,
        bm25: dict[str, float],
        text_scores: Mapping[str, float],
        visual_scores: Mapping[str, float],
        usage_counts: Mapping[str, int],
        max_usage: int,
        now: datetime,
    ) -> FeatureInput:
        return FeatureInput(
            media_type=row.media_type,
            caption=row.caption,
            extra_keywords=row.extra_keywords,
            attributes=row.attributes,
            transcript=row.transcript,
            preview_key=row.preview_key,
            tags=tags,
            created_at=row.created_at,
            query_norm=query_norm,
            terms=terms,
            text_sim=text_scores.get(row.asset_id),
            visual_sim=visual_scores.get(row.asset_id),
            bm25_norm=bm25.get(row.asset_id),
            usage_count=usage_counts.get(row.asset_id, 0),
            max_usage=max_usage,
            now=now,
        )

    @staticmethod
    def _order_rows(scored: Sequence[tuple[float, AssetRow]], sort: str) -> list[AssetRow]:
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

    def _build_reason(
        self,
        row: AssetRow,
        query_norm: str,
        tag_result: TagRouteResult,
        fulltext_result: FulltextRouteResult,
        text_scores: Mapping[str, float],
        visual_scores: Mapping[str, float],
    ) -> dict[str, Any]:
        routes: list[str] = []
        tags: list[str] = []
        keywords: list[str] = []
        terms: list[str] = []
        if row.asset_id in tag_result.details:
            routes.append("tag")
            tags, keywords = tag_result.details[row.asset_id]
        if row.asset_id in fulltext_result.details:
            routes.append("fulltext")
            terms = fulltext_result.details[row.asset_id]
        text_sim: float | None = None
        if row.asset_id in text_scores:
            routes.append("text")
            text_sim = round(clamp01(text_scores[row.asset_id]), 6)
        visual_sim: float | None = None
        if row.asset_id in visual_scores:
            routes.append("visual")
            visual_sim = round(clamp01(visual_scores[row.asset_id]), 6)
        exact = exact_match_score(row.caption, row.extra_keywords, row.attributes, query_norm)[1]
        return {
            "routes": routes,
            "tags": tags,
            "keywords": keywords,
            "fulltext_terms": terms,
            "text_sim": text_sim,
            "visual_sim": visual_sim,
            "exact": exact,
        }

    def _hint(self, total: int, notes: list[str]) -> str:
        both = "vector: unavailable" in notes and "visual: unavailable" in notes
        if total == 0:
            if both:
                return (
                    "未命中：已使用标签与全文检索；向量模型不可用，补齐后可启用语义检索"
                    "（cubby models pull），可放宽过滤条件重试"
                )
            if notes:
                return (
                    f"未命中：部分语义检索不可用（{'、'.join(notes)}），补齐后可启用完整检索"
                    "（cubby models pull），可放宽过滤条件重试"
                )
            return "未找到匹配资产：可检查查询词或放宽过滤条件后重试"
        if both:
            return "已使用标签与全文检索；向量模型当前不可用，补齐模型后可用语义检索（cubby models pull）"
        if notes:
            return f"部分语义检索不可用（{'、'.join(notes)}）；补齐模型后可用完整四路检索（cubby models pull）"
        return ""

    def _score_fused(
        self,
        conn: sqlite3.Connection,
        rows_by_id: Mapping[str, AssetRow],
        tags_map: Mapping[str, list[str]],
        query_norm: str,
        terms: list[str],
        fused: Mapping[str, float],
        fulltext_result: FulltextRouteResult,
        text_scores: Mapping[str, float],
        visual_scores: Mapping[str, float],
    ) -> list[tuple[float, AssetRow]]:
        bm25 = _bm25_normalized(fulltext_result)
        usage_counts = count_usage_by_asset(conn)
        max_usage = max(usage_counts.values(), default=0)
        now = datetime.now(UTC)
        scored: list[tuple[float, AssetRow]] = []
        for asset_id in fused:
            row = rows_by_id.get(asset_id)
            if row is None:
                continue
            feature_input = self._feature_input(
                row,
                tags_map.get(asset_id, []),
                query_norm,
                terms,
                bm25=bm25,
                text_scores=text_scores,
                visual_scores=visual_scores,
                usage_counts=usage_counts,
                max_usage=max_usage,
                now=now,
            )
            scored.append((score_candidate(feature_input), row))
        return scored

    def _load_fulltext_bundle(
        self, conn: sqlite3.Connection, ids: list[str]
    ) -> tuple[Mapping[str, AssetRow], Mapping[str, list[str]]]:
        rows_by_id = load_assets_by_ids(conn, ids)
        return rows_by_id, load_tags_for_assets(conn, list(rows_by_id))

    def _search_with_query(
        self,
        conn: sqlite3.Connection,
        filter_args: Mapping[str, Any],
        filters: Mapping[str, Any],
        terms: list[str],
    ) -> tuple[list[dict[str, Any]], int, list[str]]:
        query_norm = str(filters["query"])
        allowed = set(list_candidate_ids(conn, **filter_args))
        ranked_tags = rank_tag_matches(
            conn,
            **filter_args,
            query_norm=query_norm,
            terms=terms,
            tag_weight=TAG_WEIGHT,
            keyword_weight=KEYWORD_WEIGHT,
            k=ROUTE_K,
        )
        tag_ids = [asset_id for asset_id, _score in ranked_tags]
        tag_rows = load_assets_by_ids(conn, tag_ids)
        tag_result = tag_route_for_ids(tag_ids, tag_rows, load_tags_for_assets(conn, list(tag_rows)), query_norm, terms)
        fulltext_result = fulltext_route_lazy(conn, allowed, terms, lambda ids: self._load_fulltext_bundle(conn, ids))
        text_ids, text_scores, text_degraded = self._semantic_route(conn, "text", query_norm, allowed)
        visual_ids, visual_scores, visual_degraded = self._semantic_route(conn, "image", query_norm, allowed)
        notes = self._notes_after_routes(self.vectors.search_notes(), text_degraded, visual_degraded)
        fused = rrf_fuse(
            {"tag": tag_result.ids, "fulltext": fulltext_result.ids, "text": text_ids, "visual": visual_ids}
        )
        rows_by_id = load_assets_by_ids(conn, list(fused.keys()))
        tags_map = load_tags_for_assets(conn, list(rows_by_id))
        scored = self._score_fused(
            conn, rows_by_id, tags_map, query_norm, terms, fused, fulltext_result, text_scores, visual_scores
        )
        ordered = self._order_rows(scored, str(filters["sort"]))
        page = ordered[filters["offset"] : filters["offset"] + filters["limit"]]
        presence = self._page_presence(conn, page)
        items = [
            self._search_item(
                row, tags_map, query_norm, tag_result, fulltext_result, text_scores, visual_scores, presence
            )
            for row in page
        ]
        return items, len(ordered), notes

    def _search_item(
        self,
        row: AssetRow,
        tags_map: Mapping[str, list[str]],
        query_norm: str,
        tag_result: TagRouteResult,
        fulltext_result: FulltextRouteResult,
        text_scores: Mapping[str, float],
        visual_scores: Mapping[str, float],
        presence: VectorPresence,
    ) -> dict[str, Any]:
        item = asset_to_dict(row, tags_map.get(row.asset_id, []), self._item_status(row, presence))
        item["match_reason"] = self._build_reason(
            row, query_norm, tag_result, fulltext_result, text_scores, visual_scores
        )
        return item

    def search(self, principal: Principal, payload: Mapping[str, Any]) -> dict[str, Any]:
        filters = _normalize_filters(payload)
        with self._connection() as conn:
            filter_args: dict[str, Any] = {
                "status": str(filters["status"]),
                "media_type": filters["media_type"],
                "category": filters["category"],
                "owner": filters["owner"],
                "batch_id": filters["batch_id"],
                "include_tags": list(filters["tags"]),
                "exclude_tags": list(filters["exclude_tags"]),
                "duration_min": filters["duration_min"],
                "duration_max": filters["duration_max"],
            }
            if not filters["query"]:
                total = count_assets_filtered(conn, **filter_args)
                page_rows = list_assets_page(
                    conn,
                    **filter_args,
                    sort=str(filters["sort"]),
                    limit=int(filters["limit"]),
                    offset=int(filters["offset"]),
                )
                page_tags = load_tags_for_assets(conn, [row.asset_id for row in page_rows])
                page_presence = self._page_presence(conn, page_rows)
                result = self._list_result(page_rows, page_tags, filters, page_presence, total)
            else:
                terms = tokenize_query(str(filters["query"]))
                items, total, notes = self._search_with_query(conn, filter_args, filters, terms)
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
        page: list[AssetRow],
        tags_map: Mapping[str, list[str]],
        filters: Mapping[str, Any],
        presence: VectorPresence,
        total: int,
    ) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        for row in page:
            item = asset_to_dict(row, tags_map.get(row.asset_id, []), self._item_status(row, presence))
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
        return {
            "items": items,
            "total": total,
            "limit": filters["limit"],
            "offset": filters["offset"],
            "notes": [],
            "zero_hit": total == 0,
            "hint": self._hint(total, []),
        }
