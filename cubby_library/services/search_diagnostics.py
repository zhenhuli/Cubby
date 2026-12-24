"""检索内部诊断输出（仅评测/排障使用，不进入 REST/MCP 响应）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from cubby_library.retrieval.features import CandidateScore
from cubby_library.retrieval.gate import AdmissionEvidence
from cubby_library.storage.assets import ScoringRow


def empty_query_diagnostics(query: str = "", terms: Sequence[str] = ()) -> dict[str, Any]:
    """空查询或未启用诊断时的结构化占位。"""
    return {
        "query": query,
        "terms": list(terms),
        "empty_query": not bool(query),
        "routes": {},
        "route_ranks": {},
        "candidate_count": 0,
        "admitted_count": 0,
        "candidates": {},
    }


def build_ranking_diagnostics(
    *,
    query_norm: str,
    terms: Sequence[str],
    scoring_rows: Mapping[str, ScoringRow],
    fused: Mapping[str, float],
    route_ranks: Mapping[str, Mapping[str, int]],
    admitted_ids: set[str],
    evidence_map: Mapping[str, AdmissionEvidence],
    details: Mapping[str, CandidateScore],
    final_ranks: Mapping[str, int],
    relative_cutoff_ids: set[str] | None = None,
    extra_candidate_fields: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """把四路名次、准入门槛证据与重排分解拼成可序列化诊断对象（可选附加内部 LTR 字段）。"""
    relative_ids = relative_cutoff_ids or set()
    extra_map = extra_candidate_fields or {}
    candidates: dict[str, Any] = {}
    for asset_id in sorted(scoring_rows):
        row = scoring_rows[asset_id]
        evidence = evidence_map.get(asset_id)
        detail = details.get(asset_id)
        entry: dict[str, Any] = {
            "asset_id": asset_id,
            "media_type": row.media_type,
            "created_at": row.created_at,
            "rrf_score": round(float(fused.get(asset_id, 0.0)), 6),
            "route_ranks": {
                route: rank for route, ranks in route_ranks.items() if (rank := ranks.get(asset_id)) is not None
            },
            "gate": evidence.to_dict() if evidence is not None else None,
            "admitted": asset_id in admitted_ids,
            "relative_cutoff_excluded": asset_id in relative_ids,
            "final_rank": final_ranks.get(asset_id),
            "features": detail.to_dict() if detail is not None else None,
        }
        if asset_id in extra_map:
            entry.update(extra_map[asset_id])
        candidates[asset_id] = entry
    return {
        "query": query_norm,
        "terms": list(terms),
        "empty_query": False,
        "routes": {route: len(ranks) for route, ranks in route_ranks.items()},
        "route_ranks": {route: dict(ranks) for route, ranks in route_ranks.items()},
        "candidate_count": len(scoring_rows),
        "admitted_count": len(admitted_ids),
        "candidates": candidates,
    }
