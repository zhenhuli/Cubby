"""检索服务：硬过滤、四路召回、候选融合与重排（docs/05 §3，D-098）。"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from cubby_library.auth.principal import Principal
from cubby_library.config import Config
from cubby_library.embedding.cache import FloatArray, LoadedVectors
from cubby_library.embedding.encoders import encode_queries, encode_query
from cubby_library.embedding.provider import VectorStates, image_model_name, text_model_name
from cubby_library.embedding.worker import VectorRuntime
from cubby_library.errors import CubbyError
from cubby_library.retrieval import constants as retr_constants
from cubby_library.retrieval.constants import KEYWORD_WEIGHT, ROUTE_K, TAG_WEIGHT
from cubby_library.retrieval.ltr import resolve_ltr_params_for_request
from cubby_library.retrieval.routes import FulltextRouteResult, QueryPlan, fulltext_route_index, parse_query_plan
from cubby_library.services.search_diagnostics import empty_query_diagnostics
from cubby_library.services.search_filters import combine_neg_terms
from cubby_library.services.search_filters import filter_args as _filter_args
from cubby_library.services.search_filters import is_default_filter as _is_default_filter
from cubby_library.services.search_filters import normalize_filters as _normalize_filters
from cubby_library.services.search_hints import (
    build_search_hint,
    build_search_usage_meta,
    has_explicit_filter,
    query_stage_counts,
    resolve_zero_hit_stage,
)
from cubby_library.services.search_items import build_list_result, build_query_page
from cubby_library.services.search_multiview import (
    apply_mmr_if_requested,
    load_extra_text_views,
    merge_text_route_ids,
    update_diagnostic_ranks,
)
from cubby_library.services.search_ranking import RankingInputs, rank_query_candidates
from cubby_library.services.search_variants import (
    ExpansionContext,
    SignalInputs,
    VariantRecallRequest,
    assemble_query_signals,
    build_expansion_context,
)
from cubby_library.services.search_variants import QuerySignals as _QuerySignals
from cubby_library.storage.asset_terms import load_query_lexicon, rank_tag_matches
from cubby_library.storage.assets import (
    AssetRow,
    ScoringRow,
    candidate_filter_sql,
    count_assets_filtered,
    list_assets_page,
    list_candidate_ids,
    list_non_active_ids,
    load_scoring_rows,
    load_tags_for_assets,
)
from cubby_library.storage.db import connect, transaction
from cubby_library.storage.embeddings import VectorPresence, load_presence_for_assets
from cubby_library.storage.usage import record_usage
from cubby_library.validation import load_vocabulary

_ASSET_ID_QUERY_RE = re.compile(r"^as_[0-9a-f]{12}$")
_HASH_PREFIX_QUERY_RE = re.compile(r"^[0-9a-f]{12,64}$")


@dataclass(frozen=True)
class _SemanticOutcome:
    ids: list[str]
    scores: dict[str, float]
    degraded: bool
    loaded: LoadedVectors | None = None
    query_vector: FloatArray | None = None
    variant_vectors: tuple[FloatArray, ...] = ()


@dataclass(frozen=True)
class _QueryOutcome:
    items: list[dict[str, Any]]
    total: int
    weak_items: list[dict[str, Any]]
    notes: list[str]
    diagnostics: dict[str, Any]
    stage_counts: dict[str, int]
    zero_hit_stage: str


def _direct_hit_ids(
    conn: sqlite3.Connection,
    query_norm: str,
    filter_sql: str,
    filter_params: Sequence[object],
) -> frozenset[str]:
    """精确 asset_id 或 ≥12 位十六进制 file_hash 前缀唯一命中且通过硬过滤时返回直达 ID 集。"""
    clean = query_norm.strip().casefold()
    if _ASSET_ID_QUERY_RE.fullmatch(clean):
        rows = conn.execute(
            f"SELECT asset_id FROM assets WHERE assets.asset_id = ? AND ({filter_sql})",
            (clean, *filter_params),
        ).fetchall()
        return frozenset(str(row["asset_id"]) for row in rows)
    if _HASH_PREFIX_QUERY_RE.fullmatch(clean):
        rows = conn.execute(
            f"SELECT asset_id FROM assets WHERE substr(assets.file_hash, 1, ?) = ? AND ({filter_sql}) LIMIT 2",
            (len(clean), clean, *filter_params),
        ).fetchall()
        if len(rows) == 1:
            return frozenset({str(rows[0]["asset_id"])})
    return frozenset()


def _stage_counts_for(hard_pool: int, signals: _QuerySignals, total: int) -> dict[str, int]:
    return query_stage_counts(
        hard_filter_pool=hard_pool,
        tag_route=len(signals.tag_ids),
        fulltext_route=len(signals.fulltext_result.ids),
        text_route=len(signals.text_ids),
        visual_route=len(signals.visual_ids),
        fused=len(signals.fused),
        admitted=total,
    )


class SearchService:
    """检索主链路：硬过滤 → 四路召回 → 候选池合并 → 准入门槛与特征重排。"""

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
        extra_queries: Sequence[str] = (),
    ) -> _SemanticOutcome:
        """返回语义路 Top K 与已加载矩阵/主查询向量；有补充变体时一次批量编码并返回变体行向量。"""
        encoder = self.provider.text_encoder() if kind == "text" else self.provider.image_encoder()
        if encoder is None or (allowed is not None and not allowed):
            return _SemanticOutcome([], {}, False)
        try:
            matrix = encode_queries(encoder, [query, *extra_queries]) if extra_queries else encode_query(encoder, query)
            if matrix.ndim != 2 or matrix.shape[0] != 1 + len(extra_queries):
                raise ValueError("查询编码形状异常")
            query_vector = np.asarray(matrix[0], dtype=np.float32)
            variant_vecs = tuple(np.asarray(matrix[i], dtype=np.float32) for i in range(1, matrix.shape[0]))
        except Exception:
            return _SemanticOutcome([], {}, True)
        loaded = self.cache.load(conn, kind, encoder.model_name)
        ranked = loaded.top_k(query_vector, allowed, ROUTE_K, excluded=excluded)
        return _SemanticOutcome(
            [item[0] for item in ranked],
            {item[0]: item[1] for item in ranked},
            False,
            loaded=loaded,
            query_vector=query_vector,
            variant_vectors=variant_vecs,
        )

    def _notes_after_routes(self, base_notes: list[str], text_degraded: bool, visual_degraded: bool) -> list[str]:
        notes = list(base_notes)
        if text_degraded and "vector: unavailable" not in notes:
            notes.append("vector: unavailable")
        if visual_degraded and "visual: unavailable" not in notes:
            notes.append("visual: unavailable")
        return notes

    def _candidate_scope(
        self, conn: sqlite3.Connection, filter_args: Mapping[str, Any], exclude_asset_ids: Sequence[str] = ()
    ) -> tuple[set[str] | None, set[str] | None, list[str] | None]:
        """返回 (allowed, excluded, tag_exclude_ids)：默认且无排除 ID 时走非 active 排除集快速路径。"""
        if _is_default_filter(filter_args) and not exclude_asset_ids:
            non_active = set(list_non_active_ids(conn))
            return None, non_active, sorted(non_active)
        ids = list_candidate_ids(conn, **filter_args, exclude_asset_ids=list(exclude_asset_ids) or None)
        return set(ids), None, (list(exclude_asset_ids) if exclude_asset_ids else None)

    def _fulltext_route(
        self,
        conn: sqlite3.Connection,
        allowed: set[str] | None,
        excluded: set[str] | None,
        terms: Sequence[str],
        filter_sql: str,
        filter_params: Sequence[object],
    ) -> FulltextRouteResult:
        """全文召回把硬过滤下推到 SQL，确保先过滤再按全局 BM25 截断 Top K。"""
        return fulltext_route_index(
            conn,
            allowed,
            terms,
            excluded_ids=excluded,
            filter_sql=filter_sql,
            filter_params=filter_params,
            k=ROUTE_K,
        )

    def _merge_text_semantics(
        self,
        conn: sqlite3.Connection,
        text_out: _SemanticOutcome,
        allowed: set[str] | None,
        excluded: set[str] | None,
    ) -> tuple[list[str], dict[str, LoadedVectors]]:
        """复用已编码查询向量做多视图合并；返回合并文本路 ID 与非空额外视图矩阵。"""
        multiview = bool(retr_constants.MULTIVIEW_ENABLED)
        encoder = self.provider.text_encoder()
        model_name = encoder.model_name if encoder is not None else text_model_name(self.config)
        extra = load_extra_text_views(
            self.cache,
            conn,
            model_name,
            multiview_enabled=multiview and text_out.query_vector is not None,
        )
        merged_ids = merge_text_route_ids(
            text_out.ids,
            text_out.scores,
            extra,
            text_out.query_vector,
            allowed,
            excluded,
            route_k=ROUTE_K,
            multiview_enabled=multiview,
        )
        return list(merged_ids), extra

    def _primary_signal_inputs(
        self,
        conn: sqlite3.Connection,
        filter_args: Mapping[str, Any],
        query_norm: str,
        terms: Sequence[str],
        scope: tuple[set[str] | None, set[str] | None, list[str] | None],
        filter_sql: str,
        filter_params: Sequence[object],
        extra_queries: Sequence[str] = (),
    ) -> SignalInputs:
        allowed, excluded, tag_excl = scope
        ranked_tags = rank_tag_matches(
            conn,
            **filter_args,
            query_norm=query_norm,
            terms=list(terms),
            tag_weight=TAG_WEIGHT,
            keyword_weight=KEYWORD_WEIGHT,
            k=ROUTE_K,
            exclude_asset_ids=tag_excl,
        )
        fulltext_result = self._fulltext_route(conn, allowed, excluded, terms, filter_sql, filter_params)
        text_out = self._semantic_route(conn, "text", query_norm, allowed, excluded, extra_queries)
        visual_out = self._semantic_route(conn, "image", query_norm, allowed, excluded, extra_queries)
        merged_text_ids, extra_views = self._merge_text_semantics(conn, text_out, allowed, excluded)
        notes = self._notes_after_routes(self.vectors.search_notes(), text_out.degraded, visual_out.degraded)
        return SignalInputs(
            tag_ids=[asset_id for asset_id, _score in ranked_tags],
            fulltext=fulltext_result,
            merged_text_ids=merged_text_ids,
            text_scores=text_out.scores,
            text_loaded=text_out.loaded,
            text_query_vector=text_out.query_vector,
            visual_ids=visual_out.ids,
            visual_scores=visual_out.scores,
            visual_loaded=visual_out.loaded,
            visual_query_vector=visual_out.query_vector,
            extra_views=extra_views if retr_constants.MULTIVIEW_ENABLED else {},
            notes=notes,
            direct_ids=_direct_hit_ids(conn, query_norm, filter_sql, filter_params),
            text_variant_vecs=text_out.variant_vectors,
            image_variant_vecs=visual_out.variant_vectors,
        )

    def _collect_signals(
        self,
        conn: sqlite3.Connection,
        filter_args: Mapping[str, Any],
        query_norm: str,
        terms: Sequence[str],
        *,
        excl_ids: Sequence[str] = (),
        expansion: ExpansionContext | None = None,
    ) -> _QuerySignals:
        scope = self._candidate_scope(conn, filter_args, excl_ids)
        excl_list = list(excl_ids) or None
        filter_sql, filter_params = candidate_filter_sql(**filter_args, exclude_asset_ids=excl_list)
        variants_on = expansion is not None and expansion.enabled
        extra_q = expansion.variant_queries if variants_on and expansion is not None else ()
        inp = self._primary_signal_inputs(
            conn, filter_args, query_norm, terms, scope, filter_sql, filter_params, extra_q
        )
        req: VariantRecallRequest | None = None
        if expansion is not None and expansion.enabled:
            allowed, excluded, tag_excl = scope
            req = VariantRecallRequest(
                conn=conn,
                cache=self.cache,
                expansion=expansion,
                text_encoder=self.provider.text_encoder(),
                image_encoder=self.provider.image_encoder(),
                allowed=allowed,
                excluded=excluded,
                filter_args=filter_args,
                tag_exclude_ids=tag_excl,
                filter_sql=filter_sql,
                filter_params=filter_params,
                base_tag_ids=inp.tag_ids,
                base_fulltext=inp.fulltext,
                base_visual_ids=inp.visual_ids,
                pre_text_vecs=inp.text_variant_vecs,
                pre_image_vecs=inp.image_variant_vecs,
            )
        return assemble_query_signals(inp, req)

    def _ranking_inputs(
        self,
        signals: _QuerySignals,
        filters: Mapping[str, Any],
        plan: QueryPlan,
    ) -> tuple[RankingInputs, str | None]:
        terms = list(plan.terms)
        exclude_terms = [str(item) for item in filters.get("exclude_terms") or ()]
        neg_terms = combine_neg_terms(plan.neg_terms, list(filters.get("tags") or ()), exclude_terms)
        mode, ltr_params, fallback_note = resolve_ltr_params_for_request()
        notes = list(signals.notes)
        if fallback_note and fallback_note not in notes:
            notes.append(fallback_note)
        inputs = RankingInputs(
            query_norm=str(filters["query"]),
            terms=terms,
            sort=str(filters["sort"]),
            fused=signals.fused,
            tag_ids=signals.tag_ids,
            fulltext_result=signals.fulltext_result,
            text_scores=signals.text_scores,
            visual_scores=signals.visual_scores,
            notes=notes,
            text_model=text_model_name(self.config),
            image_model=image_model_name(self.config),
            route_ids={
                "tag": signals.tag_ids,
                "fulltext": signals.fulltext_result.ids,
                "text": signals.text_ids,
                "visual": signals.visual_ids,
            },
            neg_terms=neg_terms,
            direct_hit_ids=signals.direct_hit_ids,
            view_scores=signals.view_scores,
            ranker_mode=mode,
            ltr_params=ltr_params,
            alt_terms=signals.alt_terms,
            variant_support=signals.variant_support,
        )
        return inputs, fallback_note

    def _search_with_query(
        self,
        conn: sqlite3.Connection,
        filter_args: Mapping[str, Any],
        filters: Mapping[str, Any],
        plan: QueryPlan,
        *,
        explain: bool = False,
        expansion: ExpansionContext | None = None,
    ) -> _QueryOutcome:
        query_norm = str(filters["query"])
        terms = list(plan.terms)
        excl_ids = list(filters.get("exclude_asset_ids") or ())
        signals = self._collect_signals(conn, filter_args, query_norm, terms, excl_ids=excl_ids, expansion=expansion)
        scoring_rows: dict[str, ScoringRow] = load_scoring_rows(conn, list(signals.fused.keys()))
        tags_map = load_tags_for_assets(conn, list(scoring_rows))
        inputs, fallback_note = self._ranking_inputs(signals, filters, plan)
        ordered, presence, diagnostics, weak_rows = rank_query_candidates(
            conn, scoring_rows, tags_map, inputs, explain=explain
        )
        ordered = apply_mmr_if_requested(
            ordered,
            signals.text_scores,
            signals.loaded_text,
            diversity=str(filters.get("diversity", "off")),
            sort=str(filters["sort"]),
            query_norm=query_norm,
        )
        items, total, weak_items = build_query_page(
            conn,
            ordered,
            weak_rows,
            presence,
            tags_map,
            signals.page_context(query_norm, terms),
            int(filters["offset"]),
            int(filters["limit"]),
            self._item_status,
        )
        hard_pool = count_assets_filtered(conn, **filter_args, exclude_asset_ids=excl_ids or None)
        zero_hit_stage = resolve_zero_hit_stage(total, hard_pool, inputs.notes, len(signals.fused))
        stage_counts = _stage_counts_for(hard_pool, signals, total)
        final_diagnostics = diagnostics if diagnostics is not None else empty_query_diagnostics(query_norm, terms)
        if explain:
            update_diagnostic_ranks(final_diagnostics, ordered)
            final_diagnostics["ranker_fallback"] = fallback_note is not None
        return _QueryOutcome(
            items, total, weak_items, list(inputs.notes), final_diagnostics, stage_counts, zero_hit_stage
        )

    def search(self, principal: Principal, payload: Mapping[str, Any]) -> dict[str, Any]:
        result, _diagnostics = self._search_impl(principal, payload, explain=False)
        return result

    def search_with_diagnostics(
        self, principal: Principal, payload: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """内部评测/排障入口：返回普通检索结果与不对外暴露的特征明细。"""
        result, diagnostics = self._search_impl(principal, payload, explain=True)
        return result, diagnostics

    def _empty_query_result(
        self,
        conn: sqlite3.Connection,
        filter_args: Mapping[str, Any],
        filters: Mapping[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        excl_ids = [str(x) for x in filters.get("exclude_asset_ids") or ()]
        total = count_assets_filtered(conn, **filter_args, exclude_asset_ids=excl_ids or None)
        page_rows = list_assets_page(
            conn,
            **filter_args,
            sort=str(filters["sort"]),
            limit=int(filters["limit"]),
            offset=int(filters["offset"]),
            exclude_asset_ids=excl_ids or None,
        )
        page_tags = load_tags_for_assets(conn, [row.asset_id for row in page_rows])
        page_presence = self._page_presence(conn, page_rows)
        result = build_list_result(page_rows, page_tags, filters, page_presence, total, self._item_status)
        return result, empty_query_diagnostics()

    def _query_result(
        self,
        conn: sqlite3.Connection,
        filter_args: Mapping[str, Any],
        filters: Mapping[str, Any],
        *,
        explain: bool,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        query_norm = str(filters["query"])
        lexicon = load_query_lexicon(conn, query_norm)
        expansion = build_expansion_context(
            query_norm, list(filters.get("query_variants") or ()), self._query_aliases(), lexicon
        )
        plan = parse_query_plan(query_norm, lexicon)
        effective_filters = {**filters, "query": query_norm}
        outcome = self._search_with_query(
            conn, filter_args, effective_filters, plan, explain=explain, expansion=expansion
        )
        diagnostics = outcome.diagnostics
        if explain:
            diagnostics["original_query"] = query_norm
            diagnostics["applied_aliases"] = expansion.applied_aliases
            diagnostics["alias_variants"] = list(expansion.alias_variants)
            diagnostics["query_variants"] = list(expansion.variant_queries)
            excl_terms = [str(x) for x in filters.get("exclude_terms") or ()]
            diagnostics["neg_terms"] = combine_neg_terms(plan.neg_terms, list(filters.get("tags") or ()), excl_terms)
        result = {
            "items": outcome.items,
            "total": outcome.total,
            "limit": filters["limit"],
            "offset": filters["offset"],
            "notes": outcome.notes,
            "zero_hit": outcome.total == 0,
            "hint": build_search_hint(
                total=outcome.total,
                zero_hit_stage=outcome.zero_hit_stage,
                notes=outcome.notes,
                weak_count=len(outcome.weak_items),
                has_explicit_filter=has_explicit_filter(filters),
            ),
            "weak_items": outcome.weak_items,
            "zero_hit_stage": outcome.zero_hit_stage,
            "stage_counts": outcome.stage_counts,
        }
        return result, diagnostics

    def _search_impl(
        self, principal: Principal, payload: Mapping[str, Any], *, explain: bool
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        filters = _normalize_filters(payload)
        filter_args = _filter_args(filters)
        with self._connection() as conn:
            if not filters["query"]:
                result, diagnostics = self._empty_query_result(conn, filter_args, filters)
            else:
                result, diagnostics = self._query_result(conn, filter_args, filters, explain=explain)
            usage_meta = build_search_usage_meta(
                total=int(result["total"]),
                empty_query=not bool(filters["query"]),
                zero_hit_stage=str(result["zero_hit_stage"]),
                items=result["items"],
                filters=filters,
            )
            with transaction(conn):
                record_usage(
                    conn,
                    "search",
                    query=str(filters["query"]) or None,
                    actor=principal.actor,
                    meta=usage_meta,
                )
        return result, diagnostics
