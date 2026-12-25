"""Phase 2 LTR 排序器、diversity(MMR)、线上回退与离线训练纯函数测试（D-100）。"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from starlette.requests import Request

from cubby_library.auth.principal import host_principal
from cubby_library.embedding.cache import LoadedVectors
from cubby_library.embedding.provider import EncoderSet
from cubby_library.errors import CubbyError
from cubby_library.interfaces.mcp.tool_definitions import tool_definitions
from cubby_library.interfaces.rest.image_search_routes import _query_payload
from cubby_library.retrieval import constants as retr_constants
from cubby_library.retrieval import ltr as ltr_mod
from cubby_library.retrieval.diversity import build_matrix_similarity, mmr_rerank, should_apply_diversity
from cubby_library.retrieval.gate import AdmissionEvidence
from cubby_library.retrieval.ltr import (
    LTR_FALLBACK_NOTE,
    LTR_FEATURE_DIM,
    LTR_FEATURE_NAMES,
    LtrParams,
    clear_ltr_cache,
    extract_ltr_features,
    load_ltr_params,
    params_to_dict,
    parse_ltr_params,
    resolve_ltr_params_for_request,
)
from cubby_library.retrieval.routes import FulltextRouteResult
from cubby_library.services.search_ltr import (
    LtrEvalContext,
    apply_ltr_to_evidence,
    decide_ltr_evidence,
    ltr_features_for_candidate,
    ordered_view_keys,
)
from cubby_library.services.search_multiview import (
    apply_mmr_if_requested,
    load_extra_text_views,
    merge_text_route_ids,
    update_diagnostic_ranks,
)
from cubby_library.services.search_ranking import RankingInputs, rank_query_candidates
from cubby_library.storage.assets import ScoringRow
from cubby_library.storage.db import connect, migrate
from cubby_library.storage.embeddings import VectorPresence
from scripts.eval_kit import ltr_train as lt
from scripts.eval_kit.dataset import QueryCase
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder
from tests.helpers import create_image, harness, image_bytes, make_home, tool_err

TS1 = "2026-12-20T00:00:00Z"
TS2 = "2026-12-21T00:00:00Z"
TS3 = "2026-12-22T00:00:00Z"


def _params(**overrides: Any) -> LtrParams:
    base: dict[str, Any] = {
        "mean": (0.0,) * LTR_FEATURE_DIM,
        "scale": (1.0,) * LTR_FEATURE_DIM,
        "weights": (0.0,) * LTR_FEATURE_DIM,
        "bias": 0.0,
        "tau": 0.5,
    }
    base.update(overrides)
    return LtrParams(**base)


def _ev(**overrides: Any) -> AdmissionEvidence:
    base: dict[str, Any] = {
        "admitted": False,
        "matched_by": None,
        "field_exact": 0.0,
        "exact_field": None,
        "tag_coverage": 0.0,
        "fulltext_coverage": 0.0,
        "tag_route_hit": False,
        "fulltext_route_hit": False,
        "text_sim": None,
        "visual_sim": None,
        "text_floor": 0.51,
        "visual_floor": 0.44,
        "lexical_floor": 0.5,
    }
    base.update(overrides)
    return AdmissionEvidence(**base)


def _row(asset_id: str, media_type: str = "video", **overrides: Any) -> ScoringRow:
    base: dict[str, Any] = {
        "asset_id": asset_id,
        "media_type": media_type,
        "caption": "普通素材标题",
        "description": "普通素材描述内容用于测试排序分支行为差异",
        "extra_keywords": [],
        "attributes": {},
        "transcript": "",
        "preview_key": None,
        "created_at": TS1,
        "source_filename": "",
    }
    base.update(overrides)
    return ScoringRow(**base)


def test_ltr_feature_names_and_extraction_branches() -> None:
    assert LTR_FEATURE_NAMES == (
        "text_sim",
        "view_max_sim",
        "view_mean_sim",
        "visual_sim",
        "tag_coverage",
        "fulltext_coverage",
        "bm25_norm",
        "field_exact",
        "has_tag_route",
        "has_fulltext_route",
        "text_missing",
        "visual_missing",
        "tag_full_cov",
        "fulltext_full_cov",
        "is_audio",
        "terms_norm",
    )
    assert len(LTR_FEATURE_NAMES) == LTR_FEATURE_DIM == 16

    common = dict(
        visual_sim=None,
        tag_cov=0.0,
        fulltext_cov=0.0,
        bm25_norm=None,
        field_exact=0.0,
        tag_route_hit=False,
        fulltext_route_hit=False,
        text_missing=False,
        visual_missing=False,
        is_audio=False,
        terms_count=1,
    )
    f_none = extract_ltr_features(text_sim=None, view_scores_per_matrix=None, **common)
    assert len(f_none) == 16 and f_none[0] == 0.0 and f_none[1] == 0.0 and f_none[2] == 0.0
    f_empty = extract_ltr_features(text_sim=0.4, view_scores_per_matrix=[], **common)
    assert f_empty[1] == 0.4 and f_empty[2] == 0.0
    f_two = extract_ltr_features(text_sim=0.3, view_scores_per_matrix=[0.9, 0.1, 0.0], **common)
    assert f_two[1] == pytest.approx(0.9) and f_two[2] == pytest.approx(1.0 / 3.0)

    zero_terms = extract_ltr_features(
        text_sim=0.5,
        view_scores_per_matrix=[0.2, 0.6],
        **{**common, "tag_cov": 1.0, "fulltext_cov": 1.0, "terms_count": 0},
    )
    assert zero_terms[12] == 0.0 and zero_terms[13] == 0.0

    full_flags = extract_ltr_features(
        text_sim=0.5,
        view_scores_per_matrix=None,
        visual_sim=0.7,
        tag_cov=1.0,
        fulltext_cov=0.5,
        bm25_norm=0.8,
        field_exact=0.6,
        tag_route_hit=True,
        fulltext_route_hit=True,
        text_missing=True,
        visual_missing=True,
        is_audio=True,
        terms_count=40,
    )
    assert full_flags[3:] == (0.7, 1.0, 0.5, 0.8, 0.6, 1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 1.0, 4.0)
    neg_terms_f = extract_ltr_features(text_sim=0.5, view_scores_per_matrix=None, **{**common, "terms_count": -3})
    assert neg_terms_f[15] == 0.0


def test_ltr_params_score_roundtrip_and_logit_clip() -> None:
    weights = tuple(float(i % 3 - 1) * 0.3 for i in range(16))
    p = _params(weights=weights, bias=0.25, tau=0.62)
    feats = [0.05 * i for i in range(16)]
    expected_logit = 0.25 + sum(w * f for w, f in zip(weights, feats, strict=True))
    assert p.score(feats) == pytest.approx(1.0 / (1.0 + math.exp(-expected_logit)))
    assert p.score([1000.0] * 16) < 1.0  # logit 截断到 40，不溢出
    assert p.score([-1000.0] * 16) > 0.0  # logit 截断到 -40，不溢出
    with pytest.raises(ValueError):
        p.score([0.0] * 15)

    raw = params_to_dict(p, {"lambda_reg": 0.1, "note": "roundtrip"})
    assert parse_ltr_params(json.loads(json.dumps(raw))) == p
    assert params_to_dict(p)["training"] == {}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: [],
        lambda d: {**d, "schema_version": 2},
        lambda d: {**d, "schema_version": True},
        lambda d: {**d, "feature_names": list(reversed(LTR_FEATURE_NAMES))},
        lambda d: {**d, "feature_names": "text_sim"},
        lambda d: {**d, "mean": [0.0] * 15},
        lambda d: {**d, "mean": "bad"},
        lambda d: {**d, "mean": [True] + [0.0] * 15},
        lambda d: {**d, "mean": ["x"] + [0.0] * 15},
        lambda d: {**d, "mean": [float("nan")] + [0.0] * 15},
        lambda d: {**d, "scale": [0.0] + [1.0] * 15},
        lambda d: {**d, "scale": [-1.0] + [1.0] * 15},
        lambda d: {**d, "weights": [float("inf")] * 16},
        lambda d: {**d, "bias": True},
        lambda d: {**d, "bias": float("nan")},
        lambda d: {**d, "bias": "0.1"},
        lambda d: {**d, "tau": 0.0},
        lambda d: {**d, "tau": 1.0},
        lambda d: {**d, "tau": -0.2},
        lambda d: {**d, "training": None},
        lambda d: {k: v for k, v in d.items() if k != "training"},
    ],
)
def test_parse_ltr_params_rejects_invalid(mutate: Any) -> None:
    raw = params_to_dict(_params())
    bad = mutate(dict(raw))
    with pytest.raises(ValueError):
        parse_ltr_params(bad)


def test_load_ltr_params_cache_and_resolve(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clear_ltr_cache()
    try:
        target = tmp_path / "ltr_params.json"
        assert load_ltr_params(target) is None  # 缺失缓存 None
        p = _params(tau=0.44)
        target.write_text(json.dumps(params_to_dict(p)), encoding="utf-8")
        assert load_ltr_params(target) is None, "缓存未清理前仍返回缓存的 None"
        clear_ltr_cache()
        loaded = load_ltr_params(target)
        assert loaded == p and load_ltr_params(target) is loaded

        target.write_text("{broken json", encoding="utf-8")
        clear_ltr_cache()
        assert load_ltr_params(target) is None
        target.write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
        clear_ltr_cache()
        assert load_ltr_params(target) is None

        monkeypatch.setattr(retr_constants, "DEFAULT_RANKER_MODE", "rule")
        assert resolve_ltr_params_for_request() == ("rule", None, None)
        assert resolve_ltr_params_for_request(mode_override="other") == ("rule", None, None)
        assert resolve_ltr_params_for_request(mode_override="ltr", params_override=p) == ("ltr", p, None)

        monkeypatch.setattr(retr_constants, "DEFAULT_RANKER_MODE", "ltr")
        monkeypatch.setattr(ltr_mod, "load_ltr_params", lambda path=None: None)
        assert resolve_ltr_params_for_request() == ("rule", None, LTR_FALLBACK_NOTE)
        monkeypatch.setattr(ltr_mod, "load_ltr_params", lambda path=None: p)
        assert resolve_ltr_params_for_request() == ("ltr", p, None)
    finally:
        clear_ltr_cache()


def test_calibrate_ltr_mode_note() -> None:
    from scripts.calibrate_retrieval import _ltr_calibration_note

    rule_report = {"results": [{"diagnostics": {"ranker": "rule"}}]}
    assert _ltr_calibration_note(rule_report, "rule") == ""
    assert "规则参数校准" in _ltr_calibration_note(rule_report, "ltr")
    ltr_report = {"results": [{"diagnostics": {"ranker": "ltr"}}]}
    assert "规则参数校准" in _ltr_calibration_note(ltr_report, "rule")
    assert _ltr_calibration_note({"results": []}, "rule") == ""


def test_load_ltr_params_default_path_and_quota_break(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clear_ltr_cache()
    try:
        assert ltr_mod._default_params_path().name == "ltr_params.json"
        missing_default = tmp_path / "default_missing.json"
        monkeypatch.setattr(ltr_mod, "_default_params_path", lambda: missing_default)
        assert load_ltr_params() is None
    finally:
        clear_ltr_cache()

    from cubby_library.embedding.views import compose_view_texts

    views = compose_view_texts(
        {"media_type": "video", "category": "clip", "caption": "长" * 130, "description": ""},
        ["标" * 70],
    )
    assert len(views["summary"]) <= 160  # category_word 段因配额耗尽触发 break 不写入


def test_search_ltr_context_features_and_decisions() -> None:
    assert ordered_view_keys({"keyword": {}, "full": {}, "zzz": {}, "aaa": {}, "summary": {}}) == [
        "full",
        "summary",
        "keyword",
        "aaa",
        "zzz",
    ]
    presence = VectorPresence(
        ready_text=frozenset({"as_v"}),
        ready_image=frozenset({"as_v"}),
        failed_text=frozenset(),
        failed_image=frozenset(),
    )
    ctx = LtrEvalContext(
        view_scores={"full": {"as_v": 0.8}, "keyword": {}},
        bm25={"as_v": 0.6},
        presence=presence,
        text_unavailable=False,
        visual_unavailable=False,
        terms_count=2,
        direct_hit_ids=frozenset({"as_v"}),
    )
    ev = _ev(text_sim=0.5, visual_sim=0.4, tag_coverage=0.5, fulltext_coverage=0.5)
    feats_v = ltr_features_for_candidate(_row("as_v"), ev, ctx)
    # ordered_view_keys = ['full', 'keyword'] → per_matrix=[0.8, 0.0] → mean=0.4（固定分母）
    assert feats_v[1] == pytest.approx(0.8) and feats_v[2] == pytest.approx(0.4)
    assert feats_v[10] == 0.0 and feats_v[11] == 0.0

    feats_audio = ltr_features_for_candidate(_row("as_aud", "audio"), ev, ctx)
    assert feats_audio[10] == 1.0 and feats_audio[11] == 1.0 and feats_audio[14] == 1.0
    assert feats_audio[1] == 0.0 and feats_audio[2] == 0.0  # as_aud 不在任何矩阵 → 0.0

    ctx_no_views = replace(ctx, view_scores={}, text_unavailable=True, visual_unavailable=True)
    feats_nv = ltr_features_for_candidate(_row("as_v"), ev, ctx_no_views)
    assert feats_nv[1] == 0.5 and feats_nv[2] == 0.5 and feats_nv[10] == 1.0 and feats_nv[11] == 1.0

    neg = decide_ltr_evidence(_ev(negated=True), direct_hit=True, score=0.99, tau=0.5)
    assert neg.admitted is False and neg.matched_by is None and neg.ltr_score is None
    direct = decide_ltr_evidence(_ev(field_exact=0.0), direct_hit=True, score=0.2, tau=0.5)
    assert direct.admitted and direct.matched_by == "field_exact" and direct.ltr_score == 0.2
    exact = decide_ltr_evidence(_ev(field_exact=0.5, lexical_floor=0.5), direct_hit=False, score=0.1, tau=0.5)
    assert exact.admitted and exact.matched_by == "field_exact"
    ok = decide_ltr_evidence(_ev(), direct_hit=False, score=0.5, tau=0.5)
    assert ok.admitted and ok.matched_by == "ltr"
    no = decide_ltr_evidence(_ev(), direct_hit=False, score=0.49, tau=0.5)
    assert not no.admitted and no.matched_by is None and no.ltr_score == 0.49

    p = _params(weights=(2.0,) + (0.0,) * 15, bias=-0.5, tau=0.5)
    rule_map = {"as_v": _ev(text_sim=0.9), "as_skip": _ev(text_sim=0.9)}
    ev_map, scores, feats_map = apply_ltr_to_evidence(
        {"as_v": _row("as_v"), "as_extra_no_rule": _row("as_extra_no_rule")},
        rule_map,
        ctx,
        p,
    )
    assert set(ev_map) == {"as_v"} and set(scores) == {"as_v"} and set(feats_map) == {"as_v"}
    assert len(feats_map["as_v"]) == 16 and scores["as_v"] == pytest.approx(p.score(feats_map["as_v"]))


def test_rank_query_candidates_ltr_and_rule_modes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "rank.db"
    migrate(db)
    conn = connect(db)
    rows = {
        "as_a": _row("as_a", caption="苹果香蕉", created_at=TS1),
        "as_v": _row("as_v", caption="橙子葡萄", created_at=TS3),
        "as_c": _row("as_c", caption="普通标题三", created_at=TS2),
        "as_d": _row("as_d", caption="直达目标", created_at=TS2),
    }
    base_kw = dict(
        query_norm="苹果香蕉",
        terms=["苹果", "香蕉"],
        sort="relevance",
        fused={"as_a": 0.03, "as_v": 0.02, "as_c": 0.01, "as_d": 0.005},
        tag_ids=(),
        fulltext_result=FulltextRouteResult((), {}, {}),
        # as_v 的 text_sim=0.42 高于 0.40 佐证线（D-104）但低于 0.51 文本门槛，确保它从 visual_sim 进入相对截断流程
        text_scores={"as_a": 0.85, "as_v": 0.42, "as_c": 0.30, "as_d": 0.20},
        visual_scores={"as_a": 0.10, "as_v": 0.45, "as_c": 0.0, "as_d": 0.0},
        notes=[],
        text_model="bge-small-zh-v1.5",
        image_model="chinese-clip-vit-b16",
        direct_hit_ids=frozenset({"as_d"}),
        view_scores={"full": {"as_a": 0.60}, "keyword": {"as_a": 0.9}},
    )
    try:
        # 规则栈：as_a 走 text_sim 准入（top_semantic=0.6）；
        # as_v 的 visual_sim=0.45 被 0.83*0.6=0.498 截掉，as_d 直达排第 1
        rule_inputs = RankingInputs(**base_kw)  # type: ignore[arg-type]
        ordered_r, _p, diag_r, _w = rank_query_candidates(conn, rows, {}, rule_inputs, explain=True)
        assert [r.asset_id for r in ordered_r] == ["as_d", "as_a"]
        assert diag_r is not None and diag_r["ranker"] == "rule"
        assert diag_r["candidates"]["as_v"]["relative_cutoff_excluded"] is True
        assert diag_r["candidates"]["as_a"]["ranker"] == "rule"

        # LTR：权重全压 visual_sim，as_v 得分最高但无相对截断；as_c 低分被拒；as_d 直达且排第 1
        weights = [0.0] * 16
        weights[3] = 8.0  # visual_sim
        p_ltr = _params(weights=tuple(weights), bias=-2.0, tau=0.5)
        ltr_inputs = replace(rule_inputs, ranker_mode="ltr", ltr_params=p_ltr)
        ordered_l, _p2, diag_l, _w2 = rank_query_candidates(conn, rows, {}, ltr_inputs, explain=True)
        assert ordered_l[0].asset_id == "as_d"
        assert "as_v" in [r.asset_id for r in ordered_l] and "as_c" not in [r.asset_id for r in ordered_l]
        assert diag_l is not None and diag_l["ranker"] == "ltr"
        assert diag_l["candidates"]["as_v"]["relative_cutoff_excluded"] is False
        cand_a = diag_l["candidates"]["as_a"]
        assert cand_a["ranker"] == "ltr" and len(cand_a["ltr_features"]) == 16
        assert cand_a["gate"]["ltr_score"] is not None
        assert cand_a["features"] is not None  # explain=True 在 LTR 下仍给出规则分解供诊断

        # LTR 非 relevance 排序尊重 created_at
        ordered_time, _p3, _d3, _w3 = rank_query_candidates(
            conn, rows, {}, replace(ltr_inputs, sort="created_at_desc"), explain=False
        )
        assert next(r.asset_id for r in ordered_time) == "as_v"  # TS3 最新，非直达也排第 1

        # LTR 参数缺失时 rank_query_candidates 内部回退规则栈
        monkeypatch.setattr("cubby_library.services.search_ranking.load_ltr_params", lambda path=None: None)
        ordered_fb, _p4, diag_fb, _w4 = rank_query_candidates(
            conn, rows, {}, replace(rule_inputs, ranker_mode="ltr", ltr_params=None), explain=True
        )
        assert [r.asset_id for r in ordered_fb] == ["as_d", "as_a"]
        assert diag_fb is not None and diag_fb["ranker"] == "rule"

        # LTR 全拒绝时 weak_items 使用 LTR 后的 ev_map 且排除否定项
        high_tau = replace(p_ltr, weights=(0.0,) * 16, bias=0.0, tau=0.99)
        weak_rows = {
            "as_w1": _row("as_w1"),
            "as_wneg": _row("as_wneg"),
        }
        ordered_empty, _p5, _d5, weak = rank_query_candidates(
            conn,
            weak_rows,
            {"as_wneg": ["人声"]},
            replace(
                rule_inputs,
                query_norm="无关词",
                terms=["无关词"],
                fused={"as_w1": 0.01, "as_wneg": 0.02},
                text_scores={"as_w1": 0.55, "as_wneg": 0.58},
                visual_scores={"as_w1": 0.0, "as_wneg": 0.0},
                direct_hit_ids=frozenset(),
                neg_terms=("人声",),
                ranker_mode="ltr",
                ltr_params=high_tau,
            ),
        )
        assert ordered_empty == [] and [r.asset_id for r in weak] == ["as_w1"]
    finally:
        conn.close()


def test_diversity_pure_functions_and_multiview_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    assert should_apply_diversity("light", "relevance", "猫") is True
    assert should_apply_diversity("light", "relevance", "猫", is_image_search=True) is False
    assert should_apply_diversity("off", "relevance", "猫") is False
    assert should_apply_diversity("light", "created_at_desc", "猫") is False
    assert should_apply_diversity("light", "relevance", "   ") is False

    assert build_matrix_similarity(None)("a", "b") == 0.0
    assert build_matrix_similarity(LoadedVectors([], np.zeros((0, 2), dtype=np.float32)))("a", "b") == 0.0
    assert build_matrix_similarity(LoadedVectors(["a"], np.zeros((1, 0), dtype=np.float32)))("a", "a") == 0.0
    mat = LoadedVectors(["a", "b"], np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32))
    sim = build_matrix_similarity(mat)
    assert sim("a", "a") == pytest.approx(1.0) and sim("a", "b") == pytest.approx(0.0)
    assert sim("a", "missing") == 0.0

    assert mmr_rerank([], {}, sim) == []
    assert mmr_rerank(["a"], {}, sim) == ["a"]
    ids = ["a1", "a2", "a3", "b1", "tail"]
    qs = {"a1": 0.9, "a2": 0.85, "a3": 0.8, "b1": 0.7, "tail": 0.9}
    pair = {("a1", "a2"), ("a2", "a1"), ("a1", "a3"), ("a3", "a1"), ("a2", "a3"), ("a3", "a2")}

    def sim_dup(a: str, b: str) -> float:
        return 0.99 if (a, b) in pair else 0.0

    reranked = mmr_rerank(ids, qs, sim_dup, lambda_weight=0.85, pool_size=4)
    assert reranked[0] == "a1" and reranked[1] == "b1" and reranked[4] == "tail"
    assert sorted(reranked) == sorted(ids)
    # 完全并列时保持原名次顺序
    assert mmr_rerank(["x", "y", "z"], {"x": 0.5, "y": 0.5, "z": 0.5}, lambda a, b: 0.0) == ["x", "y", "z"]
    assert mmr_rerank(ids, qs, sim_dup, pool_size=0) == ids

    # 默认 pool_size / lambda_weight 从 constants 动态读取
    monkeypatch.setattr(retr_constants, "MMR_POOL_SIZE", 1)
    assert mmr_rerank(ids, qs, sim_dup) == ids

    rows = [_row("a1"), _row("a2"), _row("b1")]
    assert apply_mmr_if_requested([], {}, None, diversity="light", sort="relevance", query_norm="q") == []
    assert apply_mmr_if_requested(rows, {}, mat, diversity="off", sort="relevance", query_norm="q") == rows
    out = apply_mmr_if_requested(rows, {"a1": 0.9}, mat, diversity="light", sort="relevance", query_norm="q")
    assert out[0].asset_id == "a1" and {r.asset_id for r in out} == {"a1", "a2", "b1"}

    d1: dict[str, Any] = {}
    update_diagnostic_ranks(d1, rows)  # candidates 非 dict 直接返回
    d2: dict[str, Any] = {"candidates": {"a1": {"final_rank": 9}, "a2": "bad"}}
    update_diagnostic_ranks(d2, rows)
    assert d2["candidates"]["a1"]["final_rank"] == 1 and d2["candidates"]["a2"] == "bad"

    # merge_text_route_ids 边界：full_ids 中缺 full_scores 键、非 multiview 截断、空 query_vector
    merged_tie = merge_text_route_ids(
        ["b", "a"], {}, {}, np.array([1.0, 0.0]), None, None, route_k=1, multiview_enabled=False
    )
    assert merged_tie == ("b",)
    merged_sort = merge_text_route_ids(
        ["b", "a"], {}, {}, np.array([1.0, 0.0]), None, None, route_k=2, multiview_enabled=True
    )
    assert merged_sort == ("b", "a")  # 无 extra_views 直接走 full 截断

    # load_extra_text_views 覆盖 len>0 但 matrix.size==0 的跳过分支
    class _ZeroWidthMat:
        matrix = np.zeros((2, 0), dtype=np.float32)
        ids = ("a", "b")

        def __len__(self) -> int:
            return 2

    class _StubCache:
        def load(self, conn: Any, kind: str, model: str, *, view: str = "full") -> Any:
            if view == "keyword":
                return LoadedVectors(["a"], np.ones((1, 2), dtype=np.float32))
            return _ZeroWidthMat()

    got = load_extra_text_views(_StubCache(), None, "m", multiview_enabled=True)  # type: ignore[arg-type]
    assert set(got) == {"keyword"}


def _request_with_query(query_string: str) -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/search/image",
            "raw_path": b"/api/search/image",
            "query_string": query_string.encode("ascii"),
            "headers": [],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 80),
        }
    )


def test_image_search_query_payload_diversity_and_schema(tmp_path: Path) -> None:
    assert "diversity" not in _query_payload(_request_with_query("limit=5"))
    assert "diversity" not in _query_payload(_request_with_query("diversity=off"))
    assert "diversity" not in _query_payload(_request_with_query("diversity="))
    for bad in ("light", "bogus"):
        with pytest.raises(CubbyError) as excinfo:
            _query_payload(_request_with_query(f"diversity={bad}"))
        assert excinfo.value.code == "INVALID_ARGUMENT"
        assert excinfo.value.details["errors"][0]["field"] == "diversity"

    tools = {item["name"]: item for item in tool_definitions()}
    search_schema = tools["search_assets"]["inputSchema"]
    assert search_schema["properties"]["diversity"]["default"] == "off"
    by_image = tools["search_by_image"]["inputSchema"]
    assert "diversity" not in by_image["properties"] and by_image["additionalProperties"] is False

    repo_root = Path(__file__).resolve().parents[2]
    manifest = (repo_root / "MANIFEST.in").read_text(encoding="utf-8")
    assert "recursive-include cubby_library/retrieval *.json" in manifest
    pyproject = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
    assert "retrieval/*.json" in pyproject


def test_online_ltr_fallback_and_mmr_interfaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder()), start_worker=False) as (
        ctx,
        main,
        files,
    ):
        for i in range(8):
            color = (220 - i * 3, 60 + i * 2, 40) if i < 5 else (30, 180 - i * 5, 220)
            create_image(
                main,
                files,
                data=image_bytes(color=color),
                caption=f"橘猫窗台特写第{i}号" if i < 5 else f"海边蓝色海面第{i}号",
                tags=["橘猫"] if i < 5 else ["海边"],
            )
        ctx.services.vectors.worker._scan_pending()
        ctx.services.vectors.invalidate()
        svc = ctx.services.search
        query = "橘猫"

        r_omit = svc.search(host_principal(), {"query": query, "limit": 50})
        r_off = svc.search(host_principal(), {"query": query, "limit": 50, "diversity": "off"})
        assert r_omit["items"] == r_off["items"] and r_omit["total"] >= 3

        # MMR light：首条锁定、跨页拼接等于单页全量、total/weak_items 不变
        r_light = svc.search(host_principal(), {"query": query, "limit": 50, "diversity": "light"})
        pages: list[str] = []
        for offset in range(0, int(r_light["total"]), 2):
            page = svc.search(host_principal(), {"query": query, "limit": 2, "offset": offset, "diversity": "light"})
            pages.extend(item["asset_id"] for item in page["items"])
        assert pages == [item["asset_id"] for item in r_light["items"]]
        assert r_light["items"][0]["asset_id"] == r_off["items"][0]["asset_id"]
        assert r_light["total"] == r_off["total"] and r_light["weak_items"] == r_off["weak_items"]

        r_sort_light = svc.search(host_principal(), {"query": query, "sort": "created_at_desc", "diversity": "light"})
        r_sort_off = svc.search(host_principal(), {"query": query, "sort": "created_at_desc", "diversity": "off"})
        assert r_sort_light["items"] == r_sort_off["items"]

        r_empty_light = svc.search(host_principal(), {"query": "", "diversity": "light"})
        r_empty_off = svc.search(host_principal(), {"query": "", "diversity": "off"})
        assert r_empty_light["items"] == r_empty_off["items"]

        with pytest.raises(CubbyError) as err:
            svc.search(host_principal(), {"query": query, "diversity": "heavy"})
        assert err.value.code == "INVALID_ARGUMENT"

        # REST GET /api/assets 支持 diversity
        resp_ok = main.get("/api/assets", params={"q": query, "diversity": "light", "limit": 5})
        assert resp_ok.status_code == 200 and len(resp_ok.json()["items"]) > 0
        resp_bad = main.get("/api/assets", params={"q": query, "diversity": "heavy"})
        assert resp_bad.status_code == 400

        # REST 传图搜图 diversity 契约
        bad_img = main.post(
            "/api/search/image?diversity=light", content=image_bytes(), headers={"Content-Type": "image/png"}
        )
        assert bad_img.status_code == 400
        assert bad_img.json()["error"]["details"]["errors"][0]["field"] == "diversity"
        ok_img = main.post(
            "/api/search/image?diversity=off", content=image_bytes(), headers={"Content-Type": "image/png"}
        )
        assert ok_img.status_code == 200

        # MCP search_by_image 拒绝 diversity 额外字段
        err_mcp = tool_err(
            main, "search_by_image", {"image_key": "previews/2026/12/abcdef012345.png", "diversity": "off"}
        )
        assert err_mcp["code"] == "INVALID_ARGUMENT"

        # LTR 默认开启但参数缺失 → 回退规则栈，notes 有回退说明但 hint 不误导 models pull
        r_rule_diag, d_rule_diag = svc.search_with_diagnostics(host_principal(), {"query": query, "limit": 10})
        monkeypatch.setattr(retr_constants, "DEFAULT_RANKER_MODE", "ltr")
        monkeypatch.setattr(ltr_mod, "load_ltr_params", lambda path=None: None)
        clear_ltr_cache()
        r_fb, d_fb = svc.search_with_diagnostics(host_principal(), {"query": query, "limit": 10})
        assert "ranker: fallback_rule" in r_fb["notes"]
        assert "models pull" not in r_fb["hint"] and "向量模型不可用" not in r_fb["hint"]
        assert [it["asset_id"] for it in r_fb["items"]] == [it["asset_id"] for it in r_rule_diag["items"]]
        assert r_fb["zero_hit_stage"] == "none"
        assert d_fb["ranker"] == "rule" and d_fb["ranker_fallback"] is True and d_rule_diag["ranker_fallback"] is False

        # 提供探针参数时线上真实走 LTR，特征未舍入原值写入诊断；空查询不走 LTR 也不报错
        probe = _params(weights=(4.0,) + (0.0,) * 15, bias=-2.0, tau=0.35)
        monkeypatch.setattr(ltr_mod, "load_ltr_params", lambda path=None: probe)
        r_ltr, d_ltr = svc.search_with_diagnostics(host_principal(), {"query": query, "limit": 10})
        assert d_ltr["ranker"] == "ltr" and d_ltr["ranker_fallback"] is False
        assert r_ltr["total"] >= 1
        assert all("ltr_features" in d_ltr["candidates"][it["asset_id"]] for it in r_ltr["items"])
        r_ltr_empty, _d_empty = svc.search_with_diagnostics(host_principal(), {"query": "", "limit": 5})
        assert len(r_ltr_empty["items"]) == 5


# ---------------------------------------------------------------------------
# scripts/eval_kit/ltr_train.py 纯函数算法测试
# ---------------------------------------------------------------------------


def _case(case_id: str, query: str, **overrides: Any) -> QueryCase:
    base: dict[str, Any] = {
        "case_id": case_id,
        "query": query,
        "difficulty": "medium",
        "media": "video",
        "source": "manual",
        "review_status": "confirmed",
        "filters": {},
        "must_hit": (),
        "should_hit": (),
        "must_not": (),
        "zero_hit": False,
    }
    base.update(overrides)
    return QueryCase(**base)


def _inst(
    case_id: str,
    asset_id: str,
    label: int,
    *,
    feature0: float = 0.0,
    governed: bool = True,
    neg: bool = False,
    cluster: str | None = None,
) -> lt.TrainInstance:
    feats = tuple([feature0] + [0.0] * 15)
    return lt.TrainInstance(
        case_id=case_id,
        cluster_key=cluster if cluster is not None else case_id,
        asset_id=asset_id,
        features=feats,
        label=label,
        governed=governed,
        is_negative_case=neg,
    )


def test_ltr_train_clusters_labels_and_expected_sets(monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(lt.tau_candidates()) == 56 and lt.tau_candidates()[0] == 0.30 and lt.tau_candidates()[-1] == 0.85
    assert lt.is_negative_case(_case("n1", "q", difficulty="negative")) is True
    assert lt.is_negative_case(_case("n2", "q", zero_hit=True)) is True
    assert lt.is_negative_case(_case("p1", "q")) is False

    c_pos = _case("c1", "橘猫", must_hit=("as_b", "as_a"))
    c_pos2 = _case("c2", "猫咪在窗台", must_hit=("as_a", "as_b"))
    assert lt.cluster_key_for_case(c_pos) == "pos-must:as_a,as_b"
    assert lt.cluster_key_for_case(c_pos2) == lt.cluster_key_for_case(c_pos)
    assert lt.cluster_key_for_case(_case("c3", "q", should_hit=("as_x",))) == "pos-should:as_x"
    assert lt.cluster_key_for_case(_case("c4", "q")) == "pos-case:c4"
    neg_terms = lt.cluster_key_for_case(_case("n1", "摩天轮 夜晚", difficulty="negative"))
    assert neg_terms.startswith("neg-terms:")
    monkeypatch.setattr(lt, "parse_query_plan", lambda q, lexicon=(): SimpleNamespace(terms=()))
    assert lt.cluster_key_for_case(_case("n2", "  钢琴曲  ", difficulty="negative"), ()).startswith("neg-q:")

    with pytest.raises(ValueError):
        lt.fold_index("k", folds=0)
    assert lt.fold_index("k") == lt.fold_index("k") and 0 <= lt.fold_index("k", folds=5) < 5
    folds_map = lt.assign_case_folds([c_pos, c_pos2, _case("n1", "摩天轮", difficulty="negative")], folds=5)
    assert folds_map["c1"] == folds_map["c2"] and set(folds_map) == {"c1", "c2", "n1"}

    # relevance_grades 为元组对序列（QueryCase 正式类型）与 Mapping 两种形态
    id_map = {"ref1": "as_1", "ref2": "as_2"}
    resolve = lambda ref: id_map.get(ref)  # noqa: E731
    exp_tuple = lt.build_expected_sets(
        _case("g1", "q", must_hit=("ref1",), relevance_grades=(("ref2", 2), ("ref_miss", 3), ("unknown", 0))),
        resolve,
    )
    assert exp_tuple.positive == frozenset({"as_1", "as_2"})
    exp_empty = lt.build_expected_sets(_case("g2", "q"), resolve)
    assert exp_empty.positive == frozenset()
    case_dict_grade = replace(_case("g3", "q"), relevance_grades={"ref2": 2})  # type: ignore[arg-type]
    assert lt.build_expected_sets(case_dict_grade, resolve).positive == frozenset({"as_2"})

    pos_exp = lt.ExpectedSets(frozenset({"as_1"}), frozenset({"as_2"}), frozenset({"as_3"}), False)
    assert lt.relevance_label_for("as_1", pos_exp) == 1
    assert lt.relevance_label_for("as_2", pos_exp) == 0
    assert lt.relevance_label_for("as_3", pos_exp) == 0
    assert lt.relevance_label_for("as_other", pos_exp) is None
    neg_exp = lt.ExpectedSets(frozenset({"as_1"}), frozenset(), frozenset(), True)
    with pytest.raises(ValueError):
        lt.relevance_label_for("as_1", neg_exp)
    assert lt.relevance_label_for("as_9", replace(neg_exp, positive=frozenset())) == 0


def test_ltr_train_build_instances_and_weights() -> None:
    case = _case(
        "c_pos",
        "橘猫",
        must_hit=("as_g1",),
        must_not=("as_mn",),
        judged_pool=("as_top1", "as_top2", "as_top3"),
    )
    exp = lt.build_expected_sets(case, lambda r: r)
    good_feats = [0.5] * 16
    candidates = {
        "as_top1": {"rrf_score": 0.09, "ltr_features": good_feats, "gate": {"negated": False, "matched_by": None}},
        "as_top2": {"rrf_score": 0.08, "ltr_features": good_feats, "gate": {"negated": False, "matched_by": "ltr"}},
        "as_top3": {"rrf_score": 0.07, "ltr_features": good_feats, "gate": {"negated": True, "matched_by": None}},
        "as_g1": {
            "rrf_score": 0.001,
            "ltr_features": good_feats,
            "gate": {"negated": False, "matched_by": "field_exact"},
        },
        "as_mn": {"rrf_score": 0.002, "ltr_features": good_feats, "gate": {"negated": False, "matched_by": None}},
        "as_unlabeled": {"rrf_score": 0.06, "ltr_features": good_feats, "gate": {}},
    }
    insts = lt.build_train_instances(case, candidates, exp, pool_k=4)
    by_id = {i.asset_id: i for i in insts}
    # pool_k=4 纳入 judged_pool 判定的 Top3、丢弃未标注的 as_unlabeled，额外补回候选内的金标 as_g1 / as_mn
    assert set(by_id) == {"as_top1", "as_top2", "as_top3", "as_g1", "as_mn"}
    assert by_id["as_top3"].governed is False and by_id["as_g1"].governed is False
    assert by_id["as_top1"].governed is True and by_id["as_g1"].label == 1 and by_id["as_mn"].label == 0

    for bad_entry in (
        {"rrf_score": 1, "gate": {}},
        {"rrf_score": 1, "ltr_features": good_feats, "gate": None},
        {"rrf_score": 1, "ltr_features": [0.1] * 3, "gate": {}},
    ):
        with pytest.raises(ValueError):
            lt.build_train_instances(case, {"as_top1": bad_entry}, exp, pool_k=5)

    # 权重：查询内归一 + 全局类别均衡 → 正负总权重相等、总和 = N
    weighted = [
        _inst("q1", "p1", 1),
        _inst("q1", "n1", 0),
        _inst("q1", "n2", 0),
        _inst("q2", "n3", 0, neg=True),
    ]
    w = lt.compute_instance_weights(weighted)
    assert sum(w) == pytest.approx(len(weighted))
    assert w[0] == pytest.approx(w[1] + w[2] + w[3])
    assert w[1] == pytest.approx(w[2])
    assert lt.compute_instance_weights([_inst("q1", "p1", 1), _inst("q1", "p2", 1)]) == [1.0, 1.0]
    with pytest.raises(ValueError):
        lt.compute_instance_weights([])


def test_train_logreg_convergence_regularization_and_errors() -> None:
    feats = [[2.0] + [0.0] * 15, [1.5] + [0.0] * 15, [-1.5] + [0.0] * 15, [-2.0] + [0.0] * 15]
    labels = [1, 1, 0, 0]
    weights = [1.0] * 4
    m1, s1, b1, bias1, it1 = lt.train_logreg(feats, labels, weights, lambda_reg=0.01)
    m2, s2, b2, bias2, it2 = lt.train_logreg(feats, labels, weights, lambda_reg=0.01)
    assert (m1, s1, b1, bias1, it1) == (m2, s2, b2, bias2, it2), "零初始化固定超参训练必须完全可复现"
    p = LtrParams(m1, s1, b1, bias1, 0.5)
    probs = lt.predict_probs(p, feats)
    assert probs[0] > 0.85 and probs[1] > 0.85 and probs[2] < 0.15 and probs[3] < 0.15

    _m, _s, b_small, _bias, _it = lt.train_logreg(feats, labels, weights, lambda_reg=0.001)
    _m, _s, b_large, _bias2, _it2 = lt.train_logreg(feats, labels, weights, lambda_reg=100.0)
    assert math.sqrt(sum(v * v for v in b_large)) < math.sqrt(sum(v * v for v in b_small))

    # 偏置不受 L2 惩罚：特征全 0 全正标签时 bias 依然增大
    zero_feats = [[0.0] * 16 for _ in range(4)]
    _m3, _s3, b3, bias3, _it3 = lt.train_logreg(zero_feats, [1, 1, 1, 1], [1, 1, 1, 1], lambda_reg=10.0)
    assert bias3 > 0.5 and all(abs(v) < 1e-12 for v in b3)

    with pytest.raises(ValueError):
        lt.train_logreg([], [], [], lambda_reg=0.1)
    with pytest.raises(ValueError):
        lt.train_logreg(feats[:2], labels[:3], weights[:2], lambda_reg=0.1)
    with pytest.raises(ValueError):
        lt.train_logreg([[0.1] * 3], [1], [1.0], lambda_reg=0.1)
    with pytest.raises(ValueError):
        lt.train_logreg([[float("nan")] + [0.0] * 15], [1], [1.0], lambda_reg=0.1)
    with pytest.raises(ValueError):
        lt.train_logreg(feats, labels, [-1, 1, 1, 1], lambda_reg=0.1)
    with pytest.raises(ValueError):
        lt.train_logreg(feats, labels, [0.0] * 4, lambda_reg=0.1)
    with pytest.raises(ValueError):
        lt.train_logreg(feats, labels, weights, lambda_reg=-0.5)
    with pytest.raises(ValueError):
        lt.train_logreg(feats, labels, weights, lambda_reg=0.1, lr=0.0)


def test_select_tau_and_fit_fold_and_aggregate() -> None:
    with pytest.raises(ValueError):
        lt.select_tau([0.5, 0.4], [_inst("c", "a", 1)])
    non_gov = [_inst("c", "a", 1, governed=False)]
    assert lt.select_tau([0.99], non_gov) == lt.TauSelection(0.5, False, 0.0, 0)

    clean_insts = [_inst("p1", "p", 1), _inst("n1", "n", 0, neg=True)]
    sel_clean = lt.select_tau([0.80, 0.20], clean_insts)
    assert sel_clean.negative_violation is False and sel_clean.pos_recall == 1.0
    assert sel_clean.tau == pytest.approx(0.3) and sel_clean.neg_failed_cases == 0

    # 正例部分可达但某 tau 误报 → 只在零误报 tau 中选最大正例召回
    mixed_insts = [_inst("p1", "p1", 1), _inst("p1", "p2", 1), _inst("n1", "n", 0, neg=True)]
    sel_mixed = lt.select_tau([0.90, 0.45, 0.50], mixed_insts)
    assert sel_mixed.negative_violation is False and sel_mixed.pos_recall == pytest.approx(0.5)
    assert sel_mixed.tau == pytest.approx(0.51)

    # 任何 tau 都有误报 → negative_violation=True 且取误报最少组中最大（最保守）tau
    dirty_insts = [_inst("p1", "p", 1), _inst("n1", "n", 0, neg=True), _inst("n1", "n2", 0, neg=True)]
    sel_dirty = lt.select_tau([0.90, 0.96, 0.40], dirty_insts)
    assert sel_dirty.negative_violation is True and sel_dirty.neg_failed_cases == 1
    assert sel_dirty.tau == pytest.approx(0.85)

    # 无负例查询时所有 tau 均为零误报
    only_pos = [_inst("p1", "p", 1)]
    assert lt.select_tau([0.33], only_pos).tau == pytest.approx(0.30)

    with pytest.raises(ValueError):
        lt.fit_fold_model([])
    # 单簇退化分支（present_folds < 2）
    one_cluster = [_inst("q1", f"a{i}", 1, feature0=1.0 + i * 0.1, cluster="same") for i in range(4)] + [
        _inst("q2", f"b{i}", 0, feature0=-1.0 - i * 0.1, governed=False, cluster="same") for i in range(4)
    ]
    # governed=False 全为负例则 select_tau 无 governed 负例；让部分正例 governed=True 以覆盖 select_tau
    one_cluster[0] = replace(one_cluster[0], governed=True)
    p_one, info_one = lt.fit_fold_model(one_cluster)
    assert info_one["inner_fold_fallback"] is True and 0.0 < p_one.tau < 1.0

    # 多簇正常 inner 3 折分支：20 个不同簇保证覆盖 >=2 个内层折
    multi: list[lt.TrainInstance] = []
    for i in range(24):
        multi.append(_inst(f"q{i}", f"p{i}", 1, feature0=1.5 + (i % 5) * 0.1, cluster=f"pos-{i}"))
        multi.append(_inst(f"qn{i}", f"n{i}", 0, feature0=-1.5 - (i % 5) * 0.1, neg=True, cluster=f"neg-{i}"))
    p_multi, info_multi = lt.fit_fold_model(multi, lambdas=(0.01, 0.1))
    assert "inner_fold_fallback" not in info_multi
    assert info_multi["lambda_reg"] in (0.01, 0.1) and 0.01 <= p_multi.tau <= 0.99
    assert info_multi["n_instances"] == len(multi)

    assert lt.aggregate_outer_hyperparams([0.1, 0.1, 0.01], [0.2, 0.4, 0.6]) == (0.1, 0.4)
    assert lt.aggregate_outer_hyperparams([0.1, 0.01], [0.2, 0.4]) == (0.01, 0.3)
    assert lt.aggregate_outer_hyperparams([0.5], [0.001]) == (0.5, 0.01)
    with pytest.raises(ValueError):
        lt.aggregate_outer_hyperparams([], [])
    with pytest.raises(ValueError):
        lt.aggregate_outer_hyperparams([0.1], [0.3, 0.4])
