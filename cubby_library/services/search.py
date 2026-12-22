"""检索服务：硬过滤、四路召回、RRF 融合与重排（docs/05 §3）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from cubby_library.auth.principal import Principal
from cubby_library.config import Config
from cubby_library.embedding.encoders import encode_query
from cubby_library.embedding.provider import VectorStates, image_model_name, text_model_name
from cubby_library.embedding.worker import VectorRuntime
from cubby_library.errors import CubbyError
from cubby_library.retrieval.aliases import apply_vocabulary_aliases
from cubby_library.retrieval.constants import KEYWORD_WEIGHT, ROUTE_K, TAG_WEIGHT
from cubby_library.retrieval.features import clamp01, exact_match_score
from cubby_library.retrieval.routes import (
    FulltextRouteResult,
    TagRouteResult,
    fulltext_match_terms,
    fulltext_route_index,
    tag_match_details,
    tokenize_query,
)
from cubby_library.retrieval.rrf import rrf_fuse
from cubby_library.services.asset_helpers import asset_to_dict
from cubby_library.services.search_diagnostics import empty_query_diagnostics
from cubby_library.services.search_filters import filter_args as _filter_args
from cubby_library.services.search_filters import is_default_filter as _is_default_filter
from cubby_library.services.search_filters import normalize_filters as _normalize_filters
from cubby_library.services.search_ranking import RankingInputs, rank_query_candidates
from cubby_library.storage.asset_terms import load_query_lexicon, rank_tag_matches
from cubby_library.storage.assets import (
    AssetRow,
    ScoringRow,
    candidate_filter_sql,
    count_assets_filtered,
    list_assets_page,
    list_candidate_ids,
    list_non_active_ids,
    load_assets_by_ids,
    load_scoring_rows,
    load_tags_for_assets,
)
from cubby_library.storage.db import connect, transaction
from cubby_library.storage.embeddings import VectorPresence, load_presence_for_assets
from cubby_library.storage.usage import record_usage
from cubby_library.validation import load_vocabulary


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


@dataclass(frozen=True)
class _QuerySignals:
    tag_ids: list[str]
    fulltext_result: FulltextRouteResult
    text_ids: tuple[str, ...]
    visual_ids: tuple[str, ...]
    text_scores: dict[str, float]
    visual_scores: dict[str, float]
    notes: list[str]
    fused: dict[str, float]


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
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA cache_size=-16384")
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

    def _query_aliases(self) -> dict[str, str]:
        """读取词表别名；词表是可选增强，损坏时按空词表降级，不阻断检索。"""
        try:
            vocabulary = load_vocabulary(self.home)
        except CubbyError:
            return {}
        aliases = vocabulary.get("aliases")
        if not isinstance(aliases, dict):
            return {}
        return {str(key): str(value) for key, value in aliases.items()}

    def _semantic_route(
        self,
        conn: sqlite3.Connection,
        kind: str,
        query: str,
        allowed: set[str] | None,
        excluded: set[str] | None,
    ) -> tuple[list[str], dict[str, float], bool]:
        """返回 (ids, scores, degraded)；模型不可用/未生成向量时为空，查询编码失败时降级。"""
        encoder = self.provider.text_encoder() if kind == "text" else self.provider.image_encoder()
        if encoder is None or (allowed is not None and not allowed):
            return [], {}, False
        try:
            matrix = encode_query(encoder, query)
            if matrix.shape[0] < 1:
                raise ValueError("查询编码为空")
            query_vector = np.asarray(matrix[0], dtype=np.float32)
        except Exception:
            return [], {}, True
        loaded = self.cache.load(conn, kind, encoder.model_name)
        ranked = loaded.top_k(query_vector, allowed, ROUTE_K, excluded=excluded)
        return [item[0] for item in ranked], {item[0]: item[1] for item in ranked}, False

    def _notes_after_routes(self, base_notes: list[str], text_degraded: bool, visual_degraded: bool) -> list[str]:
        notes = list(base_notes)
        if text_degraded and "vector: unavailable" not in notes:
            notes.append("vector: unavailable")
        if visual_degraded and "visual: unavailable" not in notes:
            notes.append("visual: unavailable")
        return notes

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

    def _hint(self, total: int, notes: list[str], weak_count: int = 0) -> str:
        both = "vector: unavailable" in notes and "visual: unavailable" in notes
        if total == 0 and weak_count > 0:
            base = "未找到精确匹配；以下为弱相关参考，可核对素材、补充描述或换个说法后重试"
            if both:
                return base + "（向量模型不可用，当前仅使用标签与全文检索）"
            if notes:
                return base + f"（部分语义检索不可用：{'、'.join(notes)}）"
            return base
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

    def _candidate_scope(
        self, conn: sqlite3.Connection, filter_args: Mapping[str, Any]
    ) -> tuple[set[str] | None, set[str] | None, list[str] | None]:
        """返回 (allowed, excluded, tag_exclude_ids)：默认过滤只查非 active 排除集。"""
        if _is_default_filter(filter_args):
            non_active = set(list_non_active_ids(conn))
            return None, non_active, sorted(non_active)
        return set(list_candidate_ids(conn, **filter_args)), None, None

    def _fulltext_route(
        self,
        conn: sqlite3.Connection,
        allowed: set[str] | None,
        excluded: set[str] | None,
        terms: list[str],
        filter_args: Mapping[str, Any],
    ) -> FulltextRouteResult:
        """全文召回把硬过滤下推到 SQL，确保先过滤再截断 Top K。"""
        filter_sql, filter_params = candidate_filter_sql(**filter_args)
        return fulltext_route_index(
            conn,
            allowed,
            terms,
            excluded_ids=excluded,
            filter_sql=filter_sql,
            filter_params=filter_params,
        )

    def _build_query_page(
        self,
        conn: sqlite3.Connection,
        ordered: Sequence[ScoringRow],
        weak_rows: Sequence[ScoringRow],
        presence: VectorPresence,
        tags_map: Mapping[str, list[str]],
        *,
        query_norm: str,
        terms: list[str],
        tag_ids: Sequence[str],
        fulltext_result: FulltextRouteResult,
        text_scores: Mapping[str, float],
        visual_scores: Mapping[str, float],
        filters: Mapping[str, Any],
    ) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]]]:
        page_scores = ordered[filters["offset"] : filters["offset"] + filters["limit"]]
        items = self._items_for_rows(
            conn,
            page_scores,
            tags_map,
            query_norm=query_norm,
            terms=terms,
            tag_ids=tag_ids,
            fulltext_result=fulltext_result,
            text_scores=text_scores,
            visual_scores=visual_scores,
            presence=presence,
        )
        weak_items = self._items_for_rows(
            conn,
            weak_rows,
            tags_map,
            query_norm=query_norm,
            terms=terms,
            tag_ids=tag_ids,
            fulltext_result=fulltext_result,
            text_scores=text_scores,
            visual_scores=visual_scores,
            presence=presence,
        )
        return items, len(ordered), weak_items

    def _items_for_rows(
        self,
        conn: sqlite3.Connection,
        rows: Sequence[ScoringRow],
        tags_map: Mapping[str, list[str]],
        *,
        query_norm: str,
        terms: list[str],
        tag_ids: Sequence[str],
        fulltext_result: FulltextRouteResult,
        text_scores: Mapping[str, float],
        visual_scores: Mapping[str, float],
        presence: VectorPresence,
    ) -> list[dict[str, Any]]:
        if not rows:
            return []
        rows_map = load_assets_by_ids(conn, [row.asset_id for row in rows])
        page = [rows_map[row.asset_id] for row in rows if row.asset_id in rows_map]
        tag_result, fulltext_page_result = self._page_route_details(
            page, tag_ids, tags_map, fulltext_result, query_norm, terms
        )
        return [
            self._search_item(
                row, tags_map, query_norm, tag_result, fulltext_page_result, text_scores, visual_scores, presence
            )
            for row in page
        ]

    def _collect_signals(
        self,
        conn: sqlite3.Connection,
        filter_args: Mapping[str, Any],
        query_norm: str,
        terms: list[str],
    ) -> _QuerySignals:
        allowed, excluded, exclude_asset_ids = self._candidate_scope(conn, filter_args)
        ranked_tags = rank_tag_matches(
            conn,
            **filter_args,
            query_norm=query_norm,
            terms=terms,
            tag_weight=TAG_WEIGHT,
            keyword_weight=KEYWORD_WEIGHT,
            k=ROUTE_K,
            exclude_asset_ids=exclude_asset_ids,
        )
        tag_ids = [asset_id for asset_id, _score in ranked_tags]
        fulltext_result = self._fulltext_route(conn, allowed, excluded, terms, filter_args)
        text_ids, text_scores, text_degraded = self._semantic_route(conn, "text", query_norm, allowed, excluded)
        visual_ids, visual_scores, visual_degraded = self._semantic_route(conn, "image", query_norm, allowed, excluded)
        notes = self._notes_after_routes(self.vectors.search_notes(), text_degraded, visual_degraded)
        fused = rrf_fuse({"tag": tag_ids, "fulltext": fulltext_result.ids, "text": text_ids, "visual": visual_ids})
        return _QuerySignals(
            tag_ids=tag_ids,
            fulltext_result=fulltext_result,
            text_ids=tuple(text_ids),
            visual_ids=tuple(visual_ids),
            text_scores=text_scores,
            visual_scores=visual_scores,
            notes=notes,
            fused=fused,
        )

    def _search_with_query(
        self,
        conn: sqlite3.Connection,
        filter_args: Mapping[str, Any],
        filters: Mapping[str, Any],
        terms: list[str],
        *,
        explain: bool = False,
    ) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]], list[str], dict[str, Any]]:
        query_norm = str(filters["query"])
        signals = self._collect_signals(conn, filter_args, query_norm, terms)
        scoring_rows = load_scoring_rows(conn, list(signals.fused.keys()))
        tags_map = load_tags_for_assets(conn, list(scoring_rows))
        route_ids = {
            "tag": signals.tag_ids,
            "fulltext": signals.fulltext_result.ids,
            "text": signals.text_ids,
            "visual": signals.visual_ids,
        }
        inputs = RankingInputs(
            query_norm=query_norm,
            terms=terms,
            sort=str(filters["sort"]),
            fused=signals.fused,
            tag_ids=signals.tag_ids,
            fulltext_result=signals.fulltext_result,
            text_scores=signals.text_scores,
            visual_scores=signals.visual_scores,
            notes=signals.notes,
            text_model=text_model_name(self.config),
            image_model=image_model_name(self.config),
            route_ids=route_ids,
        )
        ordered, presence, diagnostics, weak_rows = rank_query_candidates(
            conn, scoring_rows, tags_map, inputs, explain=explain
        )
        items, total, weak_items = self._query_page(
            conn,
            ordered,
            weak_rows if not ordered else [],
            presence,
            tags_map,
            signals,
            query_norm,
            terms,
            filters,
        )
        final_diagnostics = diagnostics if diagnostics is not None else empty_query_diagnostics(query_norm, terms)
        return items, total, weak_items, signals.notes, final_diagnostics

    def _query_page(
        self,
        conn: sqlite3.Connection,
        ordered: Sequence[ScoringRow],
        weak_rows: Sequence[ScoringRow],
        presence: VectorPresence,
        tags_map: Mapping[str, list[str]],
        signals: _QuerySignals,
        query_norm: str,
        terms: list[str],
        filters: Mapping[str, Any],
    ) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]]]:
        return self._build_query_page(
            conn,
            ordered,
            weak_rows,
            presence,
            tags_map,
            query_norm=query_norm,
            terms=terms,
            tag_ids=signals.tag_ids,
            fulltext_result=signals.fulltext_result,
            text_scores=signals.text_scores,
            visual_scores=signals.visual_scores,
            filters=filters,
        )

    def _page_route_details(
        self,
        page: Sequence[AssetRow],
        tag_ids: Sequence[str],
        tags_map: Mapping[str, list[str]],
        fulltext_result: FulltextRouteResult,
        query_norm: str,
        terms: list[str],
    ) -> tuple[TagRouteResult, FulltextRouteResult]:
        """仅为最终分页项重建标签/全文命中解释，不为全部融合候选重复匹配。"""
        tag_id_set = set(tag_ids)
        fulltext_id_set = set(fulltext_result.ids)
        tag_details: dict[str, tuple[list[str], list[str]]] = {}
        fulltext_details: dict[str, list[str]] = {}
        for row in page:
            tags = tags_map.get(row.asset_id, [])
            if row.asset_id in tag_id_set:
                matched_tags, matched_keywords = tag_match_details(tags, row.extra_keywords, query_norm, terms)
                if matched_tags or matched_keywords:
                    tag_details[row.asset_id] = (matched_tags, matched_keywords)
            if row.asset_id in fulltext_id_set:
                matched_terms = fulltext_match_terms(row, tags, terms)
                if matched_terms:
                    fulltext_details[row.asset_id] = matched_terms
        return (
            TagRouteResult(tuple(tag_ids), tag_details),
            FulltextRouteResult(fulltext_result.ids, fulltext_details, fulltext_result.bm25_raw),
        )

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
        result, _diagnostics = self._search_impl(principal, payload, explain=False)
        return result

    def search_with_diagnostics(
        self, principal: Principal, payload: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """内部评测/排障入口：返回普通检索结果与不对外暴露的特征明细。"""
        result, diagnostics = self._search_impl(principal, payload, explain=True)
        return result, diagnostics

    def _search_impl(
        self, principal: Principal, payload: Mapping[str, Any], *, explain: bool
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        filters = _normalize_filters(payload)
        filter_args = _filter_args(filters)
        with self._connection() as conn:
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
                diagnostics = empty_query_diagnostics()
            else:
                original_query = str(filters["query"])
                rewrite = apply_vocabulary_aliases(original_query, self._query_aliases())
                query_norm = rewrite.query
                effective_filters = {**filters, "query": query_norm}
                terms = tokenize_query(query_norm, load_query_lexicon(conn, query_norm))
                items, total, weak_items, notes, diagnostics = self._search_with_query(
                    conn, filter_args, effective_filters, terms, explain=explain
                )
                if explain:
                    diagnostics["original_query"] = original_query
                    diagnostics["applied_aliases"] = rewrite.applied
                result = {
                    "items": items,
                    "total": total,
                    "limit": filters["limit"],
                    "offset": filters["offset"],
                    "notes": notes,
                    "zero_hit": total == 0,
                    "hint": self._hint(total, notes, len(weak_items)),
                    "weak_items": weak_items,
                }
            with transaction(conn):
                record_usage(
                    conn,
                    "search",
                    query=str(filters["query"]) or None,
                    actor=principal.actor,
                    meta={"total": result["total"], "empty_query": not bool(filters["query"])},
                )
        return result, diagnostics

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
