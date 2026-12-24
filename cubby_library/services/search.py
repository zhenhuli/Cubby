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
from cubby_library.embedding.encoders import encode_query
from cubby_library.embedding.provider import VectorStates, image_model_name, text_model_name
from cubby_library.embedding.worker import VectorRuntime
from cubby_library.errors import CubbyError
from cubby_library.retrieval.aliases import apply_vocabulary_aliases
from cubby_library.retrieval.constants import KEYWORD_WEIGHT, ROUTE_K, RRF_K, TAG_WEIGHT
from cubby_library.retrieval.gate import effective_neg_terms
from cubby_library.retrieval.routes import FulltextRouteResult, QueryPlan, fulltext_route_index, parse_query_plan
from cubby_library.retrieval.rrf import rrf_fuse
from cubby_library.services.search_diagnostics import empty_query_diagnostics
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
from cubby_library.services.search_items import PageContext, build_list_result, build_query_page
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
    direct_hit_ids: frozenset[str]

    def page_context(self, query_norm: str, terms: list[str]) -> PageContext:
        return PageContext(
            query_norm=query_norm,
            terms=terms,
            tag_ids=self.tag_ids,
            fulltext_result=self.fulltext_result,
            text_scores=self.text_scores,
            visual_scores=self.visual_scores,
            text_ids=self.text_ids,
            visual_ids=self.visual_ids,
            direct_hit_ids=self.direct_hit_ids,
        )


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


def _enrich_scores(outcome: _SemanticOutcome, fused_ids: Sequence[str]) -> dict[str, float]:
    """用语义路已加载矩阵与已编码查询向量给未进 Top200 的融合候选补算余弦分。"""
    merged = dict(outcome.scores)
    if outcome.loaded is None or outcome.query_vector is None:
        return merged
    missing = [asset_id for asset_id in fused_ids if asset_id not in merged]
    if missing:
        merged.update(outcome.loaded.scores_for(outcome.query_vector, missing))
    return merged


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
    ) -> _SemanticOutcome:
        """返回语义路 Top K 与已加载矩阵/查询向量（供融合候选补分）；模型或向量缺失时降级。"""
        encoder = self.provider.text_encoder() if kind == "text" else self.provider.image_encoder()
        if encoder is None or (allowed is not None and not allowed):
            return _SemanticOutcome([], {}, False)
        try:
            matrix = encode_query(encoder, query)
            if matrix.shape[0] < 1:
                raise ValueError("查询编码为空")
            query_vector = np.asarray(matrix[0], dtype=np.float32)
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
        )

    def _notes_after_routes(self, base_notes: list[str], text_degraded: bool, visual_degraded: bool) -> list[str]:
        notes = list(base_notes)
        if text_degraded and "vector: unavailable" not in notes:
            notes.append("vector: unavailable")
        if visual_degraded and "visual: unavailable" not in notes:
            notes.append("visual: unavailable")
        return notes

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

    def _collect_signals(
        self,
        conn: sqlite3.Connection,
        filter_args: Mapping[str, Any],
        query_norm: str,
        terms: Sequence[str],
    ) -> _QuerySignals:
        allowed, excluded, exclude_asset_ids = self._candidate_scope(conn, filter_args)
        filter_sql, filter_params = candidate_filter_sql(**filter_args)
        ranked_tags = rank_tag_matches(
            conn,
            **filter_args,
            query_norm=query_norm,
            terms=list(terms),
            tag_weight=TAG_WEIGHT,
            keyword_weight=KEYWORD_WEIGHT,
            k=ROUTE_K,
            exclude_asset_ids=exclude_asset_ids,
        )
        tag_ids = [asset_id for asset_id, _score in ranked_tags]
        fulltext_result = self._fulltext_route(conn, allowed, excluded, terms, filter_sql, filter_params)
        text_out = self._semantic_route(conn, "text", query_norm, allowed, excluded)
        visual_out = self._semantic_route(conn, "image", query_norm, allowed, excluded)
        notes = self._notes_after_routes(self.vectors.search_notes(), text_out.degraded, visual_out.degraded)
        routes = {"tag": tag_ids, "fulltext": fulltext_result.ids, "text": text_out.ids, "visual": visual_out.ids}
        fused = rrf_fuse(routes)
        direct_ids = _direct_hit_ids(conn, query_norm, filter_sql, filter_params)
        for asset_id in sorted(direct_ids):
            fused.setdefault(asset_id, 1.0 / (RRF_K + 1))
        fused_keys = list(fused.keys())
        return _QuerySignals(
            tag_ids=tag_ids,
            fulltext_result=fulltext_result,
            text_ids=tuple(text_out.ids),
            visual_ids=tuple(visual_out.ids),
            text_scores=_enrich_scores(text_out, fused_keys),
            visual_scores=_enrich_scores(visual_out, fused_keys),
            notes=notes,
            fused=fused,
            direct_hit_ids=direct_ids,
        )

    def _ranking_inputs(
        self,
        signals: _QuerySignals,
        filters: Mapping[str, Any],
        terms: list[str],
        neg_terms: Sequence[str],
    ) -> RankingInputs:
        return RankingInputs(
            query_norm=str(filters["query"]),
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
            route_ids={
                "tag": signals.tag_ids,
                "fulltext": signals.fulltext_result.ids,
                "text": signals.text_ids,
                "visual": signals.visual_ids,
            },
            neg_terms=neg_terms,
            direct_hit_ids=signals.direct_hit_ids,
        )

    def _search_with_query(
        self,
        conn: sqlite3.Connection,
        filter_args: Mapping[str, Any],
        filters: Mapping[str, Any],
        plan: QueryPlan,
        *,
        explain: bool = False,
    ) -> _QueryOutcome:
        query_norm = str(filters["query"])
        terms = list(plan.terms)
        neg_terms = effective_neg_terms(plan.neg_terms, filter_args.get("include_tags") or [])
        signals = self._collect_signals(conn, filter_args, query_norm, terms)
        scoring_rows: dict[str, ScoringRow] = load_scoring_rows(conn, list(signals.fused.keys()))
        tags_map = load_tags_for_assets(conn, list(scoring_rows))
        inputs = self._ranking_inputs(signals, filters, terms, neg_terms)
        ordered, presence, diagnostics, weak_rows = rank_query_candidates(
            conn, scoring_rows, tags_map, inputs, explain=explain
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
        hard_pool = count_assets_filtered(conn, **filter_args)
        zero_hit_stage = resolve_zero_hit_stage(total, hard_pool, signals.notes, len(signals.fused))
        stage_counts = query_stage_counts(
            hard_filter_pool=hard_pool,
            tag_route=len(signals.tag_ids),
            fulltext_route=len(signals.fulltext_result.ids),
            text_route=len(signals.text_ids),
            visual_route=len(signals.visual_ids),
            fused=len(signals.fused),
            admitted=total,
        )
        final_diagnostics = diagnostics if diagnostics is not None else empty_query_diagnostics(query_norm, terms)
        return _QueryOutcome(items, total, weak_items, signals.notes, final_diagnostics, stage_counts, zero_hit_stage)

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
        original_query = str(filters["query"])
        rewrite = apply_vocabulary_aliases(original_query, self._query_aliases())
        query_norm = rewrite.query
        effective_filters = {**filters, "query": query_norm}
        plan = parse_query_plan(query_norm, load_query_lexicon(conn, query_norm))
        outcome = self._search_with_query(conn, filter_args, effective_filters, plan, explain=explain)
        diagnostics = outcome.diagnostics
        if explain:
            diagnostics["original_query"] = original_query
            diagnostics["applied_aliases"] = rewrite.applied
            diagnostics["neg_terms"] = list(plan.neg_terms)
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
