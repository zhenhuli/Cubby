"""RRF（Reciprocal Rank Fusion）融合（docs/05 §3.3）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from cubby_library.retrieval.constants import ROUTE_WEIGHTS, RRF_K


def rrf_fuse(
    routes: Mapping[str, Sequence[str]],
    *,
    k: int = RRF_K,
    weights: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """同一资产在每路只计一次；rank 从 1 开始，分数为 Σ weight/(k+rank)。"""
    route_weights = weights if weights is not None else ROUTE_WEIGHTS
    scores: dict[str, float] = {}
    for route_name, ids in routes.items():
        weight = float(route_weights.get(route_name, 1.0))
        seen: set[str] = set()
        rank = 0
        for asset_id in ids:
            if asset_id in seen:
                continue
            seen.add(asset_id)
            rank += 1
            scores[asset_id] = scores.get(asset_id, 0.0) + weight / (k + rank)
    return scores
