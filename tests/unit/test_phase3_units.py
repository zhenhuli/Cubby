"""Phase 3 显式参数、变体合并、别名加法扩展与传图门槛单元测试（D-102）。"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from cubby_library.embedding.cache import LoadedVectors, VectorCache
from cubby_library.embedding.encoders import encode_queries
from cubby_library.errors import CubbyError
from cubby_library.retrieval.constants import IMAGE_QUERY_RELEVANCE_FLOORS, VARIANT_SUPPORT_BONUS
from cubby_library.retrieval.features import FeatureInput, explain_candidate, feature_values, score_candidate
from cubby_library.retrieval.gate import (
    admission_evidence,
    image_query_relevance_floor,
    image_scene_relevance_floor,
)
from cubby_library.retrieval.routes import FulltextRouteResult
from cubby_library.services import search_ranking as sr
from cubby_library.services import search_variants as sv
from cubby_library.services.search_filters import combine_neg_terms, filter_args, normalize_filters
from cubby_library.services.search_hints import build_search_hint, has_explicit_filter
from cubby_library.storage.assets import (
    ScoringRow,
    candidate_filter_sql,
    count_assets_filtered,
    list_assets_page,
    list_candidate_ids,
)
from cubby_library.storage.db import connect, migrate
from cubby_library.storage.embeddings import VectorPresence

FloatArray = NDArray[np.float32]
TS = "2026-12-20T00:00:00Z"


def _row(asset_id: str, **overrides: Any) -> ScoringRow:
    base: dict[str, Any] = {
        "asset_id": asset_id,
        "media_type": "video",
        "caption": "普通素材标题",
        "description": "普通素材描述内容用于测试排序分支行为差异",
        "extra_keywords": [],
        "attributes": {},
        "transcript": "",
        "preview_key": None,
        "created_at": TS,
        "source_filename": "",
    }
    base.update(overrides)
    return ScoringRow(**base)


def _base_filter_kw() -> dict[str, Any]:
    return dict(
        status="active",
        media_type=None,
        category=None,
        owner=None,
        batch_id=None,
        include_tags=None,
        exclude_tags=None,
        duration_min=None,
        duration_max=None,
    )


def _vec(angle_deg: float, dim: int = 2) -> FloatArray:
    v = np.zeros(dim, dtype=np.float32)
    v[0] = math.cos(math.radians(angle_deg))
    v[1] = math.sin(math.radians(angle_deg))
    return v


def test_normalize_filters_phase3_lists_and_schema_guards() -> None:
    f = normalize_filters(
        {
            "query": "  屋里  ",
            "query_variants": [" 室内 ", "屋里", "   ", "房间内"],
            "exclude_terms": [" 人声 ", "人声", " 字幕 "],
            "exclude_asset_ids": ["as_0123456789ab", "as_0123456789ab", "as_abcdef012345"],
        }
    )
    assert f["query"] == "屋里"
    assert f["query_variants"] == ["室内", "房间内"]
    assert f["exclude_terms"] == ["人声", "字幕"]
    assert f["exclude_asset_ids"] == ["as_0123456789ab", "as_abcdef012345"]
    assert set(filter_args(f)) == {
        "status",
        "media_type",
        "category",
        "owner",
        "batch_id",
        "include_tags",
        "exclude_tags",
        "duration_min",
        "duration_max",
    }
    default_f = normalize_filters({"query": "猫"})
    assert (
        default_f["query_variants"] == [] and default_f["exclude_terms"] == [] and default_f["exclude_asset_ids"] == []
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"query_variants": ["a", "b", "c", "d", "e"]},
        {"query_variants": [""]},
        {"query_variants": ["x" * 1001]},
        {"query_variants": "室内"},
        {"exclude_terms": [str(i) for i in range(21)]},
        {"exclude_terms": ["x" * 41]},
        {"exclude_asset_ids": ["as_123"]},
        {"exclude_asset_ids": ["AS_0123456789AB"]},
        {"exclude_asset_ids": ["as_0123456789ab"] * 201},
    ],
)
def test_normalize_filters_rejects_schema_invalid_phase3_params(bad: dict[str, Any]) -> None:
    with pytest.raises(CubbyError) as excinfo:
        normalize_filters({"query": "测试", **bad})
    assert excinfo.value.code == "INVALID_ARGUMENT"
    assert excinfo.value.details["guide"] == "search"


def test_combine_neg_terms_and_has_explicit_filter() -> None:
    assert combine_neg_terms(["人声", "水印"], ["人声"], ["人声", "字幕"]) == ["水印", "人声", "字幕"]
    assert combine_neg_terms([], [], []) == []
    assert combine_neg_terms(["烟"], [], ["", "字幕"]) == ["烟", "字幕"]
    assert not has_explicit_filter(normalize_filters({"query": "猫"}))
    assert has_explicit_filter(normalize_filters({"query": "猫", "exclude_terms": ["人声"]}))
    assert has_explicit_filter(normalize_filters({"query": "猫", "exclude_asset_ids": ["as_0123456789ab"]}))
    hint = build_search_hint(
        total=0,
        zero_hit_stage="admission_rejected",
        notes=[],
        weak_count=1,
        has_explicit_filter=True,
    )
    assert "显式筛选条件" in hint


def test_gate_alt_terms_max_coverage_without_diluting_or_field_exact() -> None:
    row = _row("as_1", caption="橘猫特写", extra_keywords=["橘猫"])
    tags = ["橘猫"]
    base = admission_evidence(
        row,
        query_norm="毛孩子",
        terms=["毛孩子"],
        tags=tags,
        tag_hit=False,
        fulltext_hit=False,
        text_score=0.4,
        visual_score=0.3,
        text_floor=0.51,
        visual_floor=0.44,
    )
    assert base.tag_coverage == 0.0 and base.admitted is False
    boosted = admission_evidence(
        row,
        query_norm="毛孩子",
        terms=["毛孩子"],
        tags=tags,
        tag_hit=True,
        fulltext_hit=True,
        text_score=0.4,
        visual_score=0.3,
        text_floor=0.51,
        visual_floor=0.44,
        alt_terms=[("橘猫",), ()],
    )
    assert boosted.tag_coverage == pytest.approx(1.0)
    assert boosted.fulltext_coverage == pytest.approx(1.0)
    assert boosted.matched_by == "tag_coverage" and boosted.admitted is True
    assert boosted.field_exact == base.field_exact and boosted.exact_field == base.exact_field
    neg = admission_evidence(
        row,
        query_norm="毛孩子",
        terms=["毛孩子"],
        tags=tags,
        tag_hit=True,
        fulltext_hit=True,
        text_score=0.9,
        visual_score=0.9,
        text_floor=0.51,
        visual_floor=0.44,
        neg_terms=["橘猫"],
        alt_terms=[("橘猫",)],
    )
    assert neg.negated and not neg.admitted and neg.matched_by is None


def test_image_mode_floors_and_encode_queries_prefix() -> None:
    assert IMAGE_QUERY_RELEVANCE_FLOORS["chinese-clip-vit-b16"] == 0.90
    assert image_query_relevance_floor("chinese-clip-vit-b16") == 0.90
    assert image_query_relevance_floor("unknown") == 0.90
    assert image_scene_relevance_floor("chinese-clip-vit-b16") == pytest.approx(0.83)
    assert image_scene_relevance_floor("unknown-model") == pytest.approx(0.83)

    class _Prefixed:
        query_prefix = "Q:"

        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        def encode_texts(self, texts: Any) -> FloatArray:
            batch = list(texts)
            self.calls.append(batch)
            return np.ones((len(batch), 4), dtype=np.float32)

    enc = _Prefixed()
    assert encode_queries(enc, []).shape == (0, 0) and enc.calls == []
    assert encode_queries(enc, ["屋里", "室内"]).shape == (2, 4)
    assert enc.calls == [["Q:屋里", "Q:室内"]]


def test_storage_candidate_filter_exclusions_sql_and_pushdown(tmp_path: Path) -> None:
    kw = _base_filter_kw()
    sql0, p0 = candidate_filter_sql(**kw)
    assert candidate_filter_sql(**kw, exclude_asset_ids=None) == (sql0, p0)
    assert candidate_filter_sql(**kw, exclude_asset_ids=[]) == (sql0, p0)
    sql1, p1 = candidate_filter_sql(**kw, exclude_asset_ids=["as_1", "as_1", "as_2"])
    assert "assets.asset_id NOT IN (?,?)" in sql1 and p1 == ["active", "as_1", "as_2"]

    db_path = tmp_path / "s.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        for i in (1, 2):
            conn.execute(
                "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, category, caption, description, "
                "extra_keywords_json, attributes_json, transcript, technical_json, status, revision, "
                "created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"as_{i:012x}",
                    f"images/2026/12/{i:012x}.png",
                    f"{i:064x}",
                    "image",
                    "clip",
                    f"图{i}",
                    "描述内容二十字以上足够长度用于测试",
                    "[]",
                    "{}",
                    "",
                    "{}",
                    "active",
                    1,
                    TS,
                    TS,
                ),
            )
        conn.commit()
        ids_all = [f"as_{i:012x}" for i in (1, 2)]
        assert count_assets_filtered(conn, **kw) == 2
        assert count_assets_filtered(conn, **kw, exclude_asset_ids=ids_all[:1]) == 1
        assert [r.asset_id for r in list_assets_page(conn, **kw, exclude_asset_ids=ids_all[:1])] == ids_all[1:]
        assert list_candidate_ids(conn, **kw, exclude_asset_ids=ids_all) == []
    finally:
        conn.close()


def test_expansion_context_slots_alias_order_and_empty_lexical() -> None:
    explicit = ["变体1", "变体2", "变体3", "变体4"]
    aliases = {
        "原词甲": "变体1",
        "原词乙": "规范甲",
        "原词丙": "规范乙",
        "原词丁": "规范丙",
        "原词戊": "规范丁",
    }
    ctx = sv.build_expansion_context("原词甲 原词乙 原词丙 原词丁 原词戊", explicit, aliases, [])
    assert ctx.enabled
    assert ctx.variant_queries == ("变体1", "变体2", "变体3", "变体4", "规范甲", "规范乙")
    assert ctx.alias_variants == ("规范甲", "规范乙")
    assert ctx.applied_aliases["原词甲"] == "变体1"

    only_empty = sv.build_expansion_context("主查询", ["的"], {}, [])
    assert only_empty.enabled and only_empty.alt_terms == () and only_empty.variant_terms == ()
    empty_q = sv.build_expansion_context("", ["室内"], {"屋里": "室内"}, [])
    assert not empty_q.enabled and empty_q.variant_queries == () and empty_q.applied_aliases == {}


def test_merge_helpers_and_fuse_with_direct() -> None:
    assert sv.merge_id_lists(["a", "b"], [["c", "a", "d"]], 0) == []
    assert sv.merge_id_lists(["a", "b", "c"], [["d"]], 2) == ["a", "b"]
    assert sv.merge_id_lists(["a", "b"], [["b", "c"], ["c", "d"]], 4) == ["a", "b", "c", "d"]
    assert sv.merge_max_scores([{"a": 0.5, "b": 0.2}, {"b": 0.6, "c": 0.9}], ["a", "b", "c", "d"]) == {
        "a": 0.5,
        "b": 0.6,
        "c": 0.9,
    }
    fused = sv.fuse_with_direct({"tag": ["a"], "text": ["a", "b"]}, ["z", "a"])
    assert set(fused) == {"a", "b", "z"} and fused["a"] > 0.02


class _StubEncoder:
    model_name = "stub-text"

    def __init__(self, vec: FloatArray | None = None, fail: bool = False) -> None:
        self.vec = vec
        self.fail = fail
        self.calls: list[list[str]] = []

    def encode_texts(self, texts: Any) -> FloatArray:
        batch = list(texts)
        self.calls.append(batch)
        if self.fail:
            raise RuntimeError("encode boom")
        v = self.vec if self.vec is not None else np.array([1.0, 0.0], dtype=np.float32)
        return np.stack([v for _ in batch]).astype(np.float32)


def _variant_req(conn: sqlite3.Connection, ctx: sv.ExpansionContext, enc: Any, cache: Any) -> sv.VariantRecallRequest:
    return sv.VariantRecallRequest(
        conn=conn,
        cache=cache,
        expansion=ctx,
        text_encoder=enc,
        image_encoder=enc,
        allowed=None,
        excluded=None,
        filter_args=_base_filter_kw(),
        tag_exclude_ids=None,
        filter_sql="assets.status=?",
        filter_params=("active",),
        base_tag_ids=(),
        base_fulltext=FulltextRouteResult((), {}, {}),
        base_visual_ids=(),
    )


def test_semantic_variant_encode_and_top_branches(tmp_path: Path) -> None:
    class _BadShape:
        def encode_texts(self, texts: Any) -> FloatArray:
            return np.zeros((1, 2), dtype=np.float32)

    with pytest.raises(ValueError):
        sv._batch_variant_vectors(_BadShape(), "q", ["v1", "v2"])  # type: ignore[arg-type]

    loaded = LoadedVectors(["as_a", "as_b"], np.array([[1.0, 0.0], [-1.0, 0.0]], dtype=np.float32))
    assert sv._semantic_variant_top(None, [_vec(10)], None, None) == ([], {})
    assert sv._semantic_variant_top(loaded, [], None, None) == ([], {})
    empty_loaded = LoadedVectors([], np.zeros((0, 2), dtype=np.float32))
    assert sv._semantic_variant_top(empty_loaded, [_vec(0)], None, None) == ([], {})

    ids, support = sv._semantic_variant_top(loaded, [_vec(0)], None, None)
    assert ids == ["as_a"] and support == {"as_a": 1}
    ids_two, support_two = sv._semantic_variant_top(loaded, [_vec(0), _vec(0)], None, None)
    assert ids_two == ["as_a"] and support_two == {"as_a": 2}

    db_path = tmp_path / "v.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        ctx = sv.build_expansion_context("主查询", ["变体甲"], {}, [])
        assert sv._semantic_encode_for_variants(None, "text", _variant_req(conn, ctx, None, VectorCache())) == (
            None,
            [],
            False,
        )
        r_base = _variant_req(conn, ctx, _StubEncoder(fail=True), VectorCache())
        r_empty = replace(r_base, allowed=set())
        assert sv._semantic_encode_for_variants(r_empty.text_encoder, "text", r_empty) == (None, [], False)

        failing = _StubEncoder(fail=True)
        loaded_f, vecs_f, degraded_f = sv._semantic_encode_for_variants(
            failing, "text", _variant_req(conn, ctx, failing, VectorCache())
        )
        assert loaded_f is not None and len(loaded_f) == 0 and vecs_f == [] and degraded_f is True

        ok_enc = _StubEncoder(_vec(10))
        loaded_ok, vecs_ok, deg_ok = sv._semantic_encode_for_variants(
            ok_enc, "text", _variant_req(conn, ctx, ok_enc, VectorCache())
        )
        assert deg_ok is False and len(vecs_ok) == 1 and len(ok_enc.calls) == 1 and loaded_ok is not None
    finally:
        conn.close()


def test_variant_max_scores_and_assemble_signals_merge(tmp_path: Path) -> None:
    matrix = np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    loaded = LoadedVectors(["as_a", "as_b"], matrix)
    vec_t = np.array([0.8, 0.6], dtype=np.float32)
    assert sv.variant_max_scores(loaded, [vec_t], ["as_a", "as_b", "as_missing"]) == {
        "as_a": pytest.approx(0.8),
        "as_b": pytest.approx(0.6),
    }
    assert sv.variant_max_scores(None, [vec_t], ["as_a"]) == {}
    empty_l = LoadedVectors([], np.zeros((0, 2), dtype=np.float32))
    assert sv.variant_max_scores(empty_l, [vec_t], ["as_a"]) == {}

    inp = sv.SignalInputs(
        tag_ids=["as_tag", "as_b"],
        fulltext=FulltextRouteResult(("as_tag",), {}, {"as_tag": 2.0}),
        merged_text_ids=["as_a"],
        text_scores={"as_a": 0.45},
        text_loaded=loaded,
        text_query_vector=np.array([0.5, 0.5], dtype=np.float32),
        visual_ids=["as_a"],
        visual_scores={"as_a": 0.3},
        visual_loaded=loaded,
        visual_query_vector=np.array([0.6, 0.2], dtype=np.float32),
        extra_views={},
        notes=["note0"],
        direct_ids=frozenset({"as_direct"}),
    )
    base = sv.assemble_query_signals(inp, None)
    assert base.tag_ids == ["as_tag", "as_b"] and base.alt_terms == () and base.variant_support == {}
    assert base.text_scores["as_a"] == pytest.approx(0.45)  # 主路已有分保留
    assert base.text_scores["as_b"] == pytest.approx(0.5)  # 未进主路字典的融合候选补算 [0.5,0.5]·[0,1] = 0.5
    assert "as_tag" in base.fused and "as_direct" in base.fused


def test_expand_variant_recall_lexical_and_overlay_assembly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sv, "rank_tag_matches", lambda *a, **k: [("as_tag1", 3.0), ("as_tag0", 1.0)])
    monkeypatch.setattr(
        sv,
        "fulltext_route_index",
        lambda *a, **k: FulltextRouteResult(("as_ft1", "as_tag0"), {}, {"as_ft1": 5.0, "as_tag0": 0.5}),
    )
    db_path = tmp_path / "ov.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        ctx = sv.build_expansion_context("毛孩子", ["橘猫"], {}, [])
        req = replace(
            _variant_req(conn, ctx, _StubEncoder(_vec(0)), VectorCache()),
            base_tag_ids=["as_tag0"],
            base_fulltext=FulltextRouteResult(("as_tag0",), {}, {"as_tag0": 2.0}),
            base_visual_ids=["as_v0"],
        )
        overlay = sv.expand_variant_recall(req)
        assert overlay.tag_ids == ["as_tag0", "as_tag1"]
        assert overlay.fulltext_result.ids == ("as_tag0", "as_ft1")
        assert overlay.fulltext_result.bm25_raw == {"as_ft1": 5.0, "as_tag0": 2.0}
        assert overlay.variant_text_vecs and overlay.text_degraded is False

        bad_enc = _StubEncoder(fail=True)
        req_bad = replace(req, text_encoder=bad_enc, image_encoder=bad_enc)
        overlay_bad = sv.expand_variant_recall(req_bad)
        assert overlay_bad.text_degraded and overlay_bad.image_degraded and overlay_bad.variant_text_vecs == ()

        primary_loaded = LoadedVectors(["as_tag0"], np.array([[1.0, 0.0]], dtype=np.float32))
        inp = sv.SignalInputs(
            tag_ids=["as_tag0"],
            fulltext=overlay.fulltext_result,
            merged_text_ids=[],
            text_scores={},
            text_loaded=primary_loaded,
            text_query_vector=_vec(0),
            visual_ids=[],
            visual_scores={},
            visual_loaded=None,
            visual_query_vector=None,
            extra_views={},
            notes=["vector: unavailable"],
            direct_ids=frozenset(),
        )
        out = sv.assemble_query_signals(inp, req_bad)
        assert out.notes.count("vector: unavailable") == 1 and out.notes.count("visual: unavailable") == 1
        assert out.loaded_text is primary_loaded and out.alt_terms == (("橘猫",),)
        disabled_ctx = sv.build_expansion_context("", [], {}, [])
        out_disabled = sv.assemble_query_signals(inp, replace(req, expansion=disabled_ctx))
        assert out_disabled.alt_terms == () and out_disabled.variant_terms == ()
    finally:
        conn.close()


def test_feature_tag_cov_override_and_score_consistency() -> None:
    data = FeatureInput(
        media_type="image",
        caption="标题",
        extra_keywords=[],
        attributes={},
        transcript="",
        preview_key=None,
        tags=["室内"],
        created_at=TS,
        query_norm="屋里",
        terms=["屋里"],
        text_sim=0.6,
        tag_cov_override=1.0,
    )
    values = feature_values(data)
    assert values["tag_coverage"] == pytest.approx(1.0)
    data_clamped = replace(data, tag_cov_override=1.4)
    assert feature_values(data_clamped)["tag_coverage"] == 1.0
    detail = explain_candidate(data)
    assert detail.score == pytest.approx(score_candidate(data))
    assert detail.values["tag_coverage"] == 1.0
    plain = replace(data, tag_cov_override=None)
    assert feature_values(plain)["tag_coverage"] == pytest.approx(0.0)


def test_variant_bonus_rules_and_explain_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    presence = VectorPresence(
        ready_text=frozenset({"as_a", "as_b"}),
        ready_image=frozenset({"as_a", "as_b"}),
        failed_text=frozenset(),
        failed_image=frozenset(),
    )
    monkeypatch.setattr(sr, "load_presence_for_assets", lambda *a, **k: presence)
    monkeypatch.setattr(sr, "count_usage_by_asset", lambda conn: {})

    rows = {
        "as_a": _row("as_a", created_at="2026-12-20T00:00:00Z"),
        "as_b": _row("as_b", created_at="2026-12-21T00:00:00Z"),
    }
    tags_map = {"as_a": ["普通"], "as_b": ["普通"]}

    def run(support: dict[str, int], explain: bool) -> tuple[list[str], dict[str, Any] | None]:
        inputs = sr.RankingInputs(
            query_norm="主查询词",
            terms=["主查询词"],
            sort="relevance",
            fused={"as_a": 0.02, "as_b": 0.03},
            tag_ids=[],
            fulltext_result=FulltextRouteResult((), {}, {}),
            text_scores={"as_a": 0.60, "as_b": 0.60},
            visual_scores={},
            notes=[],
            text_model="bge-small-zh-v1.5",
            image_model="chinese-clip-vit-b16",
            variant_support=support,
        )
        conn = sqlite3.connect(":memory:")
        try:
            ordered, _p, diag, _w = sr.rank_query_candidates(conn, rows, tags_map, inputs, explain=explain)
        finally:
            conn.close()
        return [r.asset_id for r in ordered], diag

    # 无 bonus 时两者基础分接近且 as_b 时间更新排第 1。
    ids_plain, diag_plain = run({}, True)
    assert ids_plain == ["as_b", "as_a"]
    assert diag_plain is not None
    score_a0 = diag_plain["candidates"]["as_a"]["features"]["score"]
    # as_a 命中 2 个变体（+0.02）后反超 as_b；explain 与在线排序一致且诊断 score 精确同步加分。
    ids_bonus, diag = run({"as_a": 2}, True)
    ids_online, _ = run({"as_a": 2}, False)
    assert ids_bonus == ids_online == ["as_a", "as_b"]
    assert diag is not None
    assert diag["candidates"]["as_a"]["features"]["score"] == pytest.approx(score_a0 + 0.02, abs=1e-5)

    from datetime import UTC, datetime

    ctx_base = sr.ScoringContext(
        query_norm="q",
        terms=[],
        bm25={},
        text_scores={},
        visual_scores={},
        usage_counts={},
        max_usage=0,
        now=datetime.now(UTC),
        text_unavailable=False,
        visual_unavailable=False,
        presence=presence,
        visual_gain=1.0,
        variant_support={"as_direct": 5, "as_a": 5},
        direct_hit_ids={"as_direct"},
    )
    assert sr._variant_bonus_for("as_direct", ctx_base) == 0.0
    assert sr._variant_bonus_for("as_a", ctx_base) == pytest.approx(3 * VARIANT_SUPPORT_BONUS)


def test_extra_branch_coverage_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    # _normalized_list raw 为空列表的分支
    assert normalize_filters({"query": "猫", "query_variants": []})["query_variants"] == []
    # merge_id_lists 循环内 break 分支
    assert sv.merge_id_lists(["a"], [["b", "c", "d"]], 2) == ["a", "b"]
    # build_expansion_context 中显式变体为空串/重复项分支
    ctx_dup = sv.build_expansion_context("屋里", ["", "室内", "室内"], {}, [])
    assert ctx_dup.variant_queries == ("室内",)

    # _lexical_variant_recall 在 variant_terms 为空（纯虚词变体 "的"）时的早退分支
    monkeypatch.setattr(
        sv,
        "rank_tag_matches",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应调用标签召回")),
    )
    base_ft = FulltextRouteResult(("as_x",), {}, {"as_x": 1.0})
    ctx_empty_terms = sv.build_expansion_context("主查询", ["的"], {}, [])
    assert ctx_empty_terms.enabled and ctx_empty_terms.variant_terms == ()
    conn = sqlite3.connect(":memory:")
    try:
        req = sv.VariantRecallRequest(
            conn=conn,
            cache=VectorCache(),
            expansion=ctx_empty_terms,
            text_encoder=None,
            image_encoder=None,
            allowed=None,
            excluded=None,
            filter_args=_base_filter_kw(),
            tag_exclude_ids=None,
            filter_sql="1=1",
            filter_params=(),
            base_tag_ids=["as_x", "as_y"],
            base_fulltext=base_ft,
            base_visual_ids=["as_x"],
        )
        overlay = sv.expand_variant_recall(req)
        assert overlay.tag_ids == ["as_x", "as_y"] and overlay.fulltext_result is base_ft
    finally:
        conn.close()


def test_ranking_with_alt_terms_passes_max_tag_coverage_to_feature_and_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    presence = VectorPresence(
        ready_text=frozenset({"as_x"}),
        ready_image=frozenset(),
        failed_text=frozenset(),
        failed_image=frozenset(),
    )
    monkeypatch.setattr(sr, "load_presence_for_assets", lambda *a, **k: presence)
    monkeypatch.setattr(sr, "count_usage_by_asset", lambda conn: {})
    row = _row("as_x", media_type="image", caption="室内窗边静物")
    inputs = sr.RankingInputs(
        query_norm="屋里",
        terms=["屋里"],
        sort="relevance",
        fused={"as_x": 0.03},
        tag_ids=["as_x"],
        fulltext_result=FulltextRouteResult(("as_x",), {}, {}),
        text_scores={"as_x": 0.40},
        visual_scores={},
        notes=[],
        text_model="bge-small-zh-v1.5",
        image_model="chinese-clip-vit-b16",
        alt_terms=(("室内",),),
    )
    conn = sqlite3.connect(":memory:")
    try:
        ordered, _p, diag, _w = sr.rank_query_candidates(conn, {"as_x": row}, {"as_x": ["室内"]}, inputs, explain=True)
    finally:
        conn.close()
    assert [r.asset_id for r in ordered] == ["as_x"]
    assert diag is not None
    assert diag["candidates"]["as_x"]["gate"]["tag_coverage"] == pytest.approx(1.0)
    assert diag["candidates"]["as_x"]["features"]["values"]["tag_coverage"] == pytest.approx(1.0)


def test_negation_value_matching_edge_rules() -> None:
    from cubby_library.retrieval.gate import is_negated_hit

    assert is_negated_hit(["猫"], [], ["猫"]) is True
    assert is_negated_hit(["猫咪"], [], ["猫"]) is False
    assert is_negated_hit(["人声伴奏"], [], ["人声"]) is True
    assert is_negated_hit(["无人声伴奏"], [], ["人声"]) is False
    assert is_negated_hit(["非人声"], [], ["人声"]) is False
