"""显式 query_variants 与词表规范词的加法扩展计划、批量编码与召回证据合并（D-102）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from cubby_library.embedding.cache import FloatArray, LoadedVectors, VectorCache
from cubby_library.embedding.encoders import ImageEncoder, TextEncoder, encode_queries
from cubby_library.retrieval.aliases import expand_vocabulary_aliases
from cubby_library.retrieval.constants import (
    KEYWORD_WEIGHT,
    MAX_EXTRA_VARIANTS,
    ROUTE_K,
    RRF_K,
    TAG_WEIGHT,
)
from cubby_library.retrieval.routes import (
    FulltextRouteResult,
    fulltext_route_index,
    parse_query_plan,
)
from cubby_library.retrieval.rrf import rrf_fuse
from cubby_library.services.search_items import PageContext
from cubby_library.services.search_multiview import build_view_score_map
from cubby_library.storage.asset_terms import rank_tag_matches


@dataclass(frozen=True)
class ExpansionContext:
    """一次检索实际生效的补充变体计划；variant_queries 为空表示未启用变体管线。"""

    query_norm: str
    variant_queries: tuple[str, ...]
    alias_variants: tuple[str, ...]
    alt_terms: tuple[tuple[str, ...], ...]
    variant_terms: tuple[str, ...]
    applied_aliases: dict[str, str]

    @property
    def enabled(self) -> bool:
        return bool(self.query_norm and self.variant_queries)


@dataclass(frozen=True)
class VariantRecallRequest:
    """计算变体召回叠加所需的全部只读输入（主候选结果在融合阶段由 SearchService 合并）。"""

    conn: sqlite3.Connection
    cache: VectorCache
    expansion: ExpansionContext
    text_encoder: TextEncoder | None
    image_encoder: ImageEncoder | None
    allowed: set[str] | None
    excluded: set[str] | None
    filter_args: Mapping[str, Any]
    tag_exclude_ids: list[str] | None
    filter_sql: str
    filter_params: Sequence[object]
    base_tag_ids: Sequence[str]
    base_fulltext: FulltextRouteResult
    base_visual_ids: Sequence[str]
    pre_text_vecs: Sequence[FloatArray] | None = None
    pre_image_vecs: Sequence[FloatArray] | None = None


@dataclass(frozen=True)
class VariantRecallOverlay:
    """变体对四路候选池的合并结果与已编码变体向量（供后续对融合全集补算余弦分）。"""

    tag_ids: list[str]
    fulltext_result: FulltextRouteResult
    text_extra_ids: list[str]
    visual_ids: list[str]
    variant_support: dict[str, int]
    variant_text_vecs: tuple[FloatArray, ...]
    variant_image_vecs: tuple[FloatArray, ...]
    loaded_text: LoadedVectors | None
    loaded_image: LoadedVectors | None
    text_degraded: bool
    image_degraded: bool


def build_expansion_context(
    query_norm: str,
    query_variants: Sequence[str],
    aliases: Mapping[str, str],
    lexicon: Iterable[str],
) -> ExpansionContext:
    """合成显式变体（优先）与词表规范词补充变体（共享 ≤MAX_EXTRA_VARIANTS 槽位），解析各组独立词项。"""
    exp = expand_vocabulary_aliases(query_norm, aliases)
    explicit: list[str] = []
    for item in query_variants:
        if item and item != query_norm and item not in explicit:
            explicit.append(item)
    explicit_set = set(explicit)
    alias_only = [c for c in exp.canonical_variants if c and c != query_norm and c not in explicit_set]
    combined = tuple((explicit + alias_only)[:MAX_EXTRA_VARIANTS])
    alias_set = set(alias_only)
    used_alias = tuple(item for item in combined if item in alias_set)
    lex = list(lexicon)
    alt_terms_list: list[tuple[str, ...]] = []
    flat_terms: list[str] = []
    for text in combined:
        terms = tuple(parse_query_plan(text, lex).terms)
        if terms and terms not in alt_terms_list:
            alt_terms_list.append(terms)
        for term in terms:
            if term not in flat_terms:
                flat_terms.append(term)
    applied = dict(exp.applied) if query_norm else {}
    return ExpansionContext(
        query_norm=query_norm,
        variant_queries=combined if query_norm else (),
        alias_variants=used_alias if query_norm else (),
        alt_terms=tuple(alt_terms_list) if query_norm else (),
        variant_terms=tuple(flat_terms) if query_norm else (),
        applied_aliases=applied,
    )


def merge_id_lists(primary: Sequence[str], extras: Sequence[Sequence[str]], k: int) -> list[str]:
    """主列表优先保序，追加额外列表中未见 ID 至上限 k（主路原顺序绝不被挤掉）。"""
    if k <= 0:
        return []
    out: list[str] = list(dict.fromkeys(primary))[:k]
    if len(out) >= k:
        return out
    seen = set(out)
    candidates = [asset_id for group in extras for asset_id in group]
    for asset_id in candidates:
        if len(out) >= k:
            break
        if asset_id not in seen:
            seen.add(asset_id)
            out.append(asset_id)
    return out


def merge_max_scores(maps: Sequence[Mapping[str, float]], keys: Sequence[str]) -> dict[str, float]:
    """对指定候选集合把多个分数字典按同 key 最大值合并（只含至少在一个字典出现的 key）。"""
    out: dict[str, float] = {}
    for asset_id in keys:
        values = [m[asset_id] for m in maps if asset_id in m]
        if values:
            out[asset_id] = max(values)
    return out


def fuse_with_direct(routes: Mapping[str, Sequence[str]], direct_ids: Iterable[str]) -> dict[str, float]:
    """四路 RRF 融合并把直达 ID 保底放入候选池（与 SearchService 原规则一致）。"""
    fused = rrf_fuse(routes)
    for asset_id in sorted(set(direct_ids)):
        fused.setdefault(asset_id, 1.0 / (RRF_K + 1))
    return fused


def _batch_variant_vectors(
    encoder: TextEncoder | ImageEncoder,
    query_norm: str,
    variant_queries: Sequence[str],
) -> list[FloatArray]:
    """对 [主查询, *变体] 一次批量编码并取变体部分行向量（第 0 行主查询由主路编码负责）。"""
    matrix = encode_queries(encoder, [query_norm, *variant_queries])
    expected = 1 + len(variant_queries)
    if matrix.ndim != 2 or matrix.shape[0] != expected or matrix.shape[1] < 1:
        raise ValueError("变体批量编码返回形状非法")
    return [np.asarray(matrix[i], dtype=np.float32) for i in range(1, expected)]


def _semantic_variant_top(
    loaded: LoadedVectors | None,
    vecs: Sequence[FloatArray],
    allowed: set[str] | None,
    excluded: set[str] | None,
) -> tuple[list[str], dict[str, int]]:
    """各补充变体向量在已加载矩阵上的 Top ROUTE_K 合并（按跨变体最高余弦降序）与命中变体计数。"""
    if loaded is None or not vecs or len(loaded) == 0:
        return [], {}
    best_sim: dict[str, float] = {}
    support: dict[str, int] = {}
    for vec in vecs:
        for asset_id, score in loaded.top_k(vec, allowed, ROUTE_K, excluded=excluded):
            best_sim[asset_id] = max(best_sim.get(asset_id, float("-inf")), float(score))
            support[asset_id] = support.get(asset_id, 0) + 1
    ordered = sorted(best_sim, key=lambda aid: (-best_sim[aid], aid))
    return ordered[:ROUTE_K], support


def _semantic_encode_for_variants(
    encoder: TextEncoder | ImageEncoder | None,
    model_modality: str,
    req: VariantRecallRequest,
) -> tuple[LoadedVectors | None, list[FloatArray], bool]:
    """为补充变体加载已缓存矩阵并一次批量编码；模型缺失或允许池为空时返回空（非降级），异常记降级。"""
    encoder_ok = encoder is not None and not (req.allowed is not None and not req.allowed)
    if not encoder_ok or encoder is None:
        return None, [], False
    loaded = req.cache.load(req.conn, model_modality, encoder.model_name)
    try:
        vecs = _batch_variant_vectors(encoder, req.expansion.query_norm, req.expansion.variant_queries)
    except Exception:
        return loaded, [], True
    return loaded, vecs, False


def _lexical_variant_recall(
    req: VariantRecallRequest,
) -> tuple[list[str], FulltextRouteResult]:
    """变体扁平词项的标签/全文补充召回：与主路结果主优先保序合并，bm25_raw 取最大。"""
    terms = list(req.expansion.variant_terms)
    if not terms:
        return list(req.base_tag_ids)[:ROUTE_K], req.base_fulltext
    tag_rows = rank_tag_matches(
        req.conn,
        **req.filter_args,
        query_norm=req.expansion.query_norm,
        terms=terms,
        tag_weight=TAG_WEIGHT,
        keyword_weight=KEYWORD_WEIGHT,
        k=ROUTE_K,
        exclude_asset_ids=req.tag_exclude_ids,
    )
    tag_ids = merge_id_lists(req.base_tag_ids, [[aid for aid, _ in tag_rows]], ROUTE_K)
    ft_extra = fulltext_route_index(
        req.conn,
        req.allowed,
        terms,
        excluded_ids=req.excluded,
        filter_sql=req.filter_sql,
        filter_params=req.filter_params,
        k=ROUTE_K,
    )
    ft_ids = merge_id_lists(req.base_fulltext.ids, [ft_extra.ids], ROUTE_K)
    bm25 = dict(ft_extra.bm25_raw)
    for aid, value in req.base_fulltext.bm25_raw.items():
        bm25[aid] = max(value, bm25.get(aid, value))
    return tag_ids, FulltextRouteResult(tuple(ft_ids), {}, bm25)


def _resolve_variant_vecs(
    req: VariantRecallRequest,
    modality: str,
    encoder: TextEncoder | ImageEncoder | None,
    pre: Sequence[FloatArray] | None,
) -> tuple[LoadedVectors | None, list[FloatArray], bool]:
    """优先复用主路已批量编码好的变体向量（零重复编码）；未提供时按编码器批量编码。"""
    if pre is not None:
        loaded = req.cache.load(req.conn, modality, encoder.model_name) if encoder is not None else None
        return loaded, list(pre), False
    return _semantic_encode_for_variants(encoder, modality, req)


def expand_variant_recall(req: VariantRecallRequest) -> VariantRecallOverlay:
    """执行补充变体的四路候选叠加（复用或批量编码变体向量），返回供分数补算的叠加结果。"""
    loaded_text, text_vecs, text_degraded = _resolve_variant_vecs(req, "text", req.text_encoder, req.pre_text_vecs)
    loaded_image, image_vecs, image_degraded = _resolve_variant_vecs(
        req, "image", req.image_encoder, req.pre_image_vecs
    )
    text_extra_ids, support = _semantic_variant_top(loaded_text, text_vecs, req.allowed, req.excluded)
    variant_visual_ids, _ = _semantic_variant_top(loaded_image, image_vecs, req.allowed, req.excluded)
    tag_ids, fulltext_result = _lexical_variant_recall(req)
    visual_ids = merge_id_lists(req.base_visual_ids, [variant_visual_ids], ROUTE_K)
    return VariantRecallOverlay(
        tag_ids=tag_ids,
        fulltext_result=fulltext_result,
        text_extra_ids=text_extra_ids,
        visual_ids=visual_ids,
        variant_support=support,
        variant_text_vecs=tuple(text_vecs),
        variant_image_vecs=tuple(image_vecs),
        loaded_text=loaded_text,
        loaded_image=loaded_image,
        text_degraded=text_degraded,
        image_degraded=image_degraded,
    )


def variant_max_scores(
    loaded: LoadedVectors | None, vecs: Sequence[FloatArray], asset_ids: Sequence[str]
) -> dict[str, float]:
    """用已加载矩阵为融合候选补算各补充变体向量的最大余弦（不重新编码查询）。"""
    scores: list[dict[str, float]] = []
    if loaded is not None and loaded.matrix.size > 0:
        for vec in vecs:
            scores.append(loaded.scores_for(vec, asset_ids))
    return merge_max_scores(scores, asset_ids)


@dataclass(frozen=True)
class SignalInputs:
    """SearchService 主路已算出的原始信号，供基础组装与变体组装共用同一份收口逻辑。"""

    tag_ids: Sequence[str]
    fulltext: FulltextRouteResult
    merged_text_ids: Sequence[str]
    text_scores: Mapping[str, float]
    text_loaded: LoadedVectors | None
    text_query_vector: FloatArray | None
    visual_ids: Sequence[str]
    visual_scores: Mapping[str, float]
    visual_loaded: LoadedVectors | None
    visual_query_vector: FloatArray | None
    extra_views: Mapping[str, LoadedVectors]
    notes: Sequence[str]
    direct_ids: frozenset[str]
    text_variant_vecs: tuple[FloatArray, ...] = ()
    image_variant_vecs: tuple[FloatArray, ...] = ()


@dataclass(frozen=True)
class QuerySignals:
    """一次非空查询四路收口后的候选池、分数、多视图与变体附加证据。"""

    tag_ids: list[str]
    fulltext_result: FulltextRouteResult
    text_ids: tuple[str, ...]
    visual_ids: tuple[str, ...]
    text_scores: dict[str, float]
    visual_scores: dict[str, float]
    notes: list[str]
    fused: dict[str, float]
    direct_hit_ids: frozenset[str]
    view_scores: Mapping[str, Mapping[str, float]]
    loaded_text: LoadedVectors | None
    alt_terms: tuple[tuple[str, ...], ...] = ()
    variant_terms: tuple[str, ...] = ()
    variant_support: Mapping[str, int] = field(default_factory=dict)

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
            variant_terms=self.variant_terms,
        )


def _enrich_primary(
    base_scores: Mapping[str, float],
    loaded: LoadedVectors | None,
    query_vector: FloatArray | None,
    keys: Sequence[str],
) -> dict[str, float]:
    """与原 _enrich_scores 等价：先用主路 Top 分，再用已加载矩阵给未进 Top 的候选补分。"""
    merged = dict(base_scores)
    if loaded is None or query_vector is None:
        return merged
    missing = [asset_id for asset_id in keys if asset_id not in merged]
    if missing:
        merged.update(loaded.scores_for(query_vector, missing))
    return merged


def _append_note_once(notes: list[str], note: str) -> None:
    if note not in notes:
        notes.append(note)


def _variant_overlay_fields(
    req: VariantRecallRequest | None, text_ids: list[str], visual_ids: list[str]
) -> tuple[list[str], list[str], VariantRecallOverlay | None]:
    """若变体计划启用则执行叠加召回，返回更新后的文本/视觉路 ID 与叠加对象。"""
    if req is None or not req.expansion.enabled:
        return text_ids, visual_ids, None
    overlay = expand_variant_recall(req)
    return merge_id_lists(text_ids, [overlay.text_extra_ids], ROUTE_K), overlay.visual_ids, overlay


def assemble_query_signals(inp: SignalInputs, req: VariantRecallRequest | None = None) -> QuerySignals:
    """主路四路收口组装；仅当提供启用变体的 req 时叠加变体补充召回与多证据最大值。"""
    text_ids = list(inp.merged_text_ids)
    visual_ids = list(inp.visual_ids)
    text_ids, visual_ids, overlay = _variant_overlay_fields(req, text_ids, visual_ids)
    tag_ids = overlay.tag_ids if overlay is not None else list(inp.tag_ids)
    fulltext_result = overlay.fulltext_result if overlay is not None else inp.fulltext
    variant_support = overlay.variant_support if overlay is not None else {}
    alt_terms = req.expansion.alt_terms if overlay is not None and req is not None else ()
    variant_terms = req.expansion.variant_terms if overlay is not None and req is not None else ()
    notes = list(inp.notes)
    loaded_text = (overlay.loaded_text or inp.text_loaded) if overlay is not None else inp.text_loaded
    routes = {"tag": tag_ids, "fulltext": fulltext_result.ids, "text": text_ids, "visual": visual_ids}
    fused = fuse_with_direct(routes, inp.direct_ids)
    fused_keys = list(fused.keys())
    text_scores = _enrich_primary(inp.text_scores, inp.text_loaded, inp.text_query_vector, fused_keys)
    visual_scores = _enrich_primary(inp.visual_scores, inp.visual_loaded, inp.visual_query_vector, fused_keys)
    if overlay is not None:
        extra_t = variant_max_scores(overlay.loaded_text, overlay.variant_text_vecs, fused_keys)
        extra_v = variant_max_scores(overlay.loaded_image, overlay.variant_image_vecs, fused_keys)
        text_scores = merge_max_scores([text_scores, extra_t], fused_keys)
        visual_scores = merge_max_scores([visual_scores, extra_v], fused_keys)
        if overlay.text_degraded:
            _append_note_once(notes, "vector: unavailable")
        if overlay.image_degraded:
            _append_note_once(notes, "visual: unavailable")
    view_scores = build_view_score_map(text_scores, inp.extra_views, inp.text_query_vector, fused_keys)
    return QuerySignals(
        tag_ids=tag_ids,
        fulltext_result=fulltext_result,
        text_ids=tuple(text_ids),
        visual_ids=tuple(visual_ids),
        text_scores=text_scores,
        visual_scores=visual_scores,
        notes=notes,
        fused=fused,
        direct_hit_ids=inp.direct_ids,
        view_scores=view_scores,
        loaded_text=loaded_text,
        alt_terms=alt_terms,
        variant_terms=variant_terms,
        variant_support=variant_support,
    )
