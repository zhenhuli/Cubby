"""轻量多样性重排（贪心 MMR，D-100 docs/05 §3.8）：纯函数、前缀稳定、分页安全。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from cubby_library.retrieval import constants as retr_constants

TIE_EPSILON = 1e-12


class MatrixLike(Protocol):
    """仅需 ids 与二维矩阵属性的轻量协议（兼容 LoadedVectors 而不产生跨层依赖）。"""

    ids: tuple[str, ...]
    matrix: Any


def should_apply_diversity(diversity: str, sort: str, query_norm: str, *, is_image_search: bool = False) -> bool:
    """仅当非传图搜图、非空查询、sort='relevance' 且 diversity='light' 时触发。"""
    if is_image_search:
        return False
    if diversity != "light" or sort != "relevance":
        return False
    return bool(query_norm.strip())


def build_matrix_similarity(loaded: MatrixLike | None) -> Callable[[str, str], float]:
    """返回候选两两余弦相似度闭包：直接对已加载矩阵行做点积，无向量或缺矩阵记 0.0。"""
    if loaded is None or not loaded.ids or getattr(loaded.matrix, "size", 0) == 0:
        return lambda _a, _b: 0.0
    index_map = {asset_id: idx for idx, asset_id in enumerate(loaded.ids)}
    matrix = loaded.matrix

    def sim(a: str, b: str) -> float:
        ia = index_map.get(a)
        ib = index_map.get(b)
        if ia is None or ib is None:
            return 0.0
        return float(matrix[ia] @ matrix[ib])

    return sim


def _max_pair_sim(
    candidate: str,
    selected: Sequence[str],
    similarity_fn: Callable[[str, str], float],
    pair_cache: dict[tuple[str, str], float],
) -> float:
    max_sim = 0.0
    for chosen in selected:
        key = (candidate, chosen)
        sim = pair_cache.get(key)
        if sim is None:
            sim = float(similarity_fn(candidate, chosen))
            pair_cache[key] = sim
            pair_cache[(chosen, candidate)] = sim
        if sim > max_sim:
            max_sim = sim
    return max_sim


def mmr_rerank(
    ids: Sequence[str],
    query_scores: Mapping[str, float],
    similarity_fn: Callable[[str, str], float],
    *,
    lambda_weight: float | None = None,
    pool_size: int | None = None,
) -> list[str]:
    """对已准入前 pool_size 候选做贪心 MMR 全序重排，pool_size 之后保持原顺序拼接。

    首条锁定为原列表第 1 名不变，从第 2 步起在池内剩余候选中选 mmr 最大者；
    候选按原名次顺序遍历，分差 <= TIE_EPSILON 时不替换当前最优（自然保留原名次靠前者）。
    """
    lw = retr_constants.MMR_LAMBDA if lambda_weight is None else lambda_weight
    ps = retr_constants.MMR_POOL_SIZE if pool_size is None else pool_size
    original = list(ids)
    limit = max(0, int(ps))
    pool = original[:limit]
    tail = original[limit:]
    if len(pool) <= 1:
        return original
    selected: list[str] = [pool[0]]
    selected_set = {pool[0]}
    pair_cache: dict[tuple[str, str], float] = {}
    while len(selected) < len(pool):
        best_item: str | None = None
        best_score = 0.0
        for candidate in pool:
            if candidate in selected_set:
                continue
            max_sim = _max_pair_sim(candidate, selected, similarity_fn, pair_cache)
            q_sim = float(query_scores.get(candidate, 0.0))
            mmr = lw * q_sim - (1.0 - lw) * max_sim
            if best_item is None or mmr > best_score + TIE_EPSILON:
                best_item = candidate
                best_score = mmr
        assert best_item is not None
        selected.append(best_item)
        selected_set.add(best_item)
    return selected + tail
