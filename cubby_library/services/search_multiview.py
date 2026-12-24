"""多视图文本语义路合并与轻量多样性重排接线（D-100，docs/05 §3.2/§3.8）。

保持查询只编码一次：多视图矩阵复用 _semantic_route 已编码的 query_vector 做点积。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

from cubby_library.embedding.cache import LoadedVectors, VectorCache
from cubby_library.embedding.views import TEXT_EXTRA_VIEWS
from cubby_library.retrieval.diversity import build_matrix_similarity, mmr_rerank, should_apply_diversity
from cubby_library.storage.assets import ScoringRow


def load_extra_text_views(
    cache: VectorCache,
    conn: sqlite3.Connection,
    model_name: str,
    *,
    multiview_enabled: bool,
) -> dict[str, LoadedVectors]:
    """按需懒加载非空的多视图文本矩阵（multiview_enabled=False 时返回空字典）。"""
    if not multiview_enabled:
        return {}
    loaded: dict[str, LoadedVectors] = {}
    for view in TEXT_EXTRA_VIEWS:
        matrix = cache.load(conn, "text", model_name, view=view)
        if len(matrix) == 0 or matrix.matrix.size == 0:
            continue
        loaded[view] = matrix
    return loaded


def merge_text_route_ids(
    full_ids: Sequence[str],
    full_scores: Mapping[str, float],
    extra_views: Mapping[str, LoadedVectors],
    query_vector: Any,
    allowed: set[str] | None,
    excluded: set[str] | None,
    *,
    route_k: int,
    multiview_enabled: bool,
) -> tuple[str, ...]:
    """合并 full 与各启用视图 Top200 ID，按跨视图最高余弦分降序（同分 asset_id 升序）取前 route_k。"""
    if not multiview_enabled or query_vector is None or not extra_views:
        return tuple(full_ids[:route_k])
    best_sim: dict[str, float] = {aid: float(score) for aid, score in full_scores.items()}
    for aid in full_ids:
        best_sim.setdefault(aid, float(full_scores.get(aid, 0.0)))
    for matrix in extra_views.values():
        for aid, score in matrix.top_k(query_vector, allowed, route_k, excluded=excluded):
            if score > best_sim.get(aid, float("-inf")):
                best_sim[aid] = score
    ranked = sorted(best_sim.items(), key=lambda item: (-item[1], item[0]))[:route_k]
    return tuple(aid for aid, _score in ranked)


def build_view_score_map(
    full_text_scores: Mapping[str, float],
    extra_views: Mapping[str, LoadedVectors],
    query_vector: Any,
    fused_ids: Sequence[str],
) -> dict[str, dict[str, float]]:
    """构造 LTR 多视图特征用的 {view: {asset_id: score}}（full 直接用已补全 text_scores）。"""
    result: dict[str, dict[str, float]] = {"full": dict(full_text_scores)}
    if query_vector is None:
        return result
    for view, matrix in extra_views.items():
        result[view] = matrix.scores_for(query_vector, fused_ids)
    return result


def apply_mmr_if_requested(
    ordered: Sequence[ScoringRow],
    text_scores: Mapping[str, float],
    loaded_full: LoadedVectors | None,
    *,
    diversity: str,
    sort: str,
    query_norm: str,
) -> list[ScoringRow]:
    """满足 light + relevance + 非空查询条件时对已准入列表做 MMR 全序重排；否则原样返回。"""
    rows = list(ordered)
    if not rows or not should_apply_diversity(diversity, sort, query_norm):
        return rows
    by_id = {row.asset_id: row for row in rows}
    ids = list(by_id)
    query_scores = {aid: text_scores.get(aid, 0.0) for aid in ids}
    reordered_ids = mmr_rerank(ids, query_scores, build_matrix_similarity(loaded_full))
    return [by_id[aid] for aid in reordered_ids if aid in by_id]


def update_diagnostic_ranks(diagnostics: dict[str, Any], ordered: Sequence[ScoringRow]) -> None:
    """MMR 改变顺序后同步内部诊断中的 final_rank，保证诊断与公开 items 顺序一致。"""
    candidates = diagnostics.get("candidates")
    if not isinstance(candidates, dict):
        return
    for rank, row in enumerate(ordered, 1):
        entry = candidates.get(row.asset_id)
        if isinstance(entry, dict):
            entry["final_rank"] = rank
