"""阶段 4 单元测试：RRF、重排特征与标签路（docs/05 §3）。"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any

import pytest

from cubby_library.retrieval import constants, features, routes, rrf
from cubby_library.retrieval.features import (
    FeatureInput,
    clamp01,
    exact_match_score,
    freshness_score,
    quality_score,
    score_candidate,
    tag_coverage,
    usage_score,
)
from cubby_library.retrieval.routes import (
    TagRouteResult,
    fulltext_route,
    fulltext_route_index,
    tag_route,
    tokenize_query,
)
from cubby_library.storage.asset_terms import rank_tag_matches
from cubby_library.storage.assets import AssetRow, candidate_filter_sql, get_asset_row, insert_fts_row
from cubby_library.storage.db import connect, migrate, utc_now_iso


def _row(
    asset_id: str,
    *,
    caption: str = "标题",
    extra_keywords: list[str] | None = None,
    attributes: dict[str, Any] | None = None,
    tags_note: str = "",
) -> AssetRow:
    return AssetRow(
        asset_id=asset_id,
        asset_key=f"images/2026/12/{asset_id}.png",
        file_hash="a" * 64,
        media_type="image",
        category="",
        caption=caption,
        description=tags_note,
        extra_keywords=extra_keywords or [],
        attributes=attributes or {},
        transcript="",
        technical={},
        preview_key=None,
        proxy_key=None,
        status="active",
        revision=1,
        owner="本机",
        batch_id="",
        created_at="2026-12-17T00:00:00Z",
        updated_at="2026-12-17T00:00:00Z",
        archived_at=None,
    )


def _input(**overrides: Any) -> FeatureInput:
    values: dict[str, Any] = {
        "media_type": "image",
        "caption": "标题",
        "extra_keywords": [],
        "attributes": {},
        "transcript": "",
        "preview_key": None,
        "tags": [],
        "created_at": "2026-12-17T00:00:00Z",
        "query_norm": "查询",
        "terms": ["查询"],
        "now": datetime(2026, 12, 17, tzinfo=UTC),
    }
    values.update(overrides)
    return FeatureInput(**values)


def test_constants_are_single_source_and_normalized() -> None:
    assert constants.ROUTE_NAMES == ("tag", "fulltext", "text", "visual")
    assert math.isclose(sum(constants.RERANK_WEIGHTS.values()), 1.0, abs_tol=1e-9)
    assert set(constants.ROUTE_WEIGHTS) == set(constants.ROUTE_NAMES)
    assert constants.ROUTE_K == 200 and constants.RRF_K == 60


def test_rrf_fusion_formula_dedupe_and_weights() -> None:
    fused = rrf.rrf_fuse({"tag": ["a", "b", "a"], "fulltext": ["b", "c"]}, k=60)
    assert math.isclose(fused["a"], 1 / 61)
    assert math.isclose(fused["b"], 1 / 62 + 1 / 61)
    assert math.isclose(fused["c"], 1 / 62)
    weighted = rrf.rrf_fuse({"tag": ["a"], "visual": ["a"]}, k=10, weights={"tag": 2.0})
    assert math.isclose(weighted["a"], 2.0 / 11 + 1.0 / 11)
    assert rrf.rrf_fuse({}) == {}


def test_tag_coverage_and_exact_match() -> None:
    assert tag_coverage(["海边"], [], "海边日落", ["海边日落"]) == 0.5
    assert math.isclose(tag_coverage(["海边"], ["日落"], "海边日落", ["海边", "日落"]), 0.75)
    assert tag_coverage([], ["日落"], "日落", ["日落"]) == 0.5
    assert tag_coverage(["无关"], [], "海边", ["海边"]) == 0.0
    assert tag_coverage(["海边"], [], "海边", []) == 0.0
    long_query = "适合城市旅游vlog的视频素材"
    assert math.isclose(tag_coverage(["城市"], [], long_query, [long_query]), len("城市") / len(long_query))
    assert exact_match_score("海边 日落", [], {}, "海边 日落") == (1.0, "caption")
    assert exact_match_score("这里是海边日落风景", [], {}, "海边日落")[0] == pytest.approx(
        0.8 * len("海边日落") / len("这里是海边日落风景")
    )
    assert exact_match_score("标题", ["海边日落"], {}, "海边日落") == (0.7, "extra_keywords")
    assert exact_match_score("标题", [], {"地点": "海边日落海岸"}, "海边日落")[0] == pytest.approx(0.5 * 4 / 6)
    assert exact_match_score("标题", ["阳光"], {}, "早上阳光照在海面上")[0] == pytest.approx(
        0.7 * len("阳光") / len("早上阳光照在海面上")
    )
    assert exact_match_score("标题", [], {"数量": 3}, "海边") == (0.0, None)
    assert exact_match_score("标题", [], {}, "") == (0.0, None)
    assert exact_match_score("title", ["Sea"], {}, "sea") == (0.7, "extra_keywords")


def test_quality_scores_by_media_type() -> None:
    assert (
        quality_score(
            media_type="image",
            preview_key=None,
            transcript="",
            attributes={"a": 1},
            extra_keywords=["k"],
            tags=["1", "2", "3"],
        )
        == 1.0
    )
    assert (
        quality_score(
            media_type="image", preview_key=None, transcript="", attributes={}, extra_keywords=[], tags=["1", "2"]
        )
        == 0.0
    )
    video_full = quality_score(
        media_type="video",
        preview_key="previews/x.jpg",
        transcript="逐字稿",
        attributes={"a": 1},
        extra_keywords=["k"],
        tags=["1", "2", "3"],
    )
    assert video_full == 1.0
    video_partial = quality_score(
        media_type="video",
        preview_key="previews/x.jpg",
        transcript="",
        attributes={},
        extra_keywords=[],
        tags=[],
    )
    assert math.isclose(video_partial, 0.2)
    audio_partial = quality_score(
        media_type="audio",
        preview_key=None,
        transcript="有内容",
        attributes={"a": 1},
        extra_keywords=[],
        tags=["1", "2"],
    )
    assert math.isclose(audio_partial, 0.4)


def test_freshness_usage_and_clamp() -> None:
    now = datetime(2026, 12, 17, 0, 0, 0, tzinfo=UTC)
    assert freshness_score("2026-12-17T00:00:00Z", now) == 1.0
    assert freshness_score("2026-11-17T00:00:00Z", now) == 0.5
    assert freshness_score("2026-10-18T00:00:00Z", now) == 0.25
    assert freshness_score("2027-01-01T00:00:00Z", now) == 1.0
    assert freshness_score("bad-date", now) == 0.0
    naive = datetime(2026, 12, 17, 0, 0, 0)
    assert freshness_score("2026-12-17T00:00:00Z", naive) == 1.0
    assert usage_score(0, 5) == 0.0 and usage_score(3, 0) == 0.0
    assert usage_score(3, 3) == 1.0
    assert math.isclose(usage_score(1, 3), math.log(2) / math.log(4))
    assert clamp01(float("nan")) == 0.0 and clamp01(-1.0) == 0.0 and clamp01(2.0) == 1.0


def test_feature_values_missing_and_temporary_renormalized_score() -> None:
    data = _input(
        text_sim=1.5,
        visual_sim=-0.5,
        bm25_norm=0.4,
        caption="查询",
        attributes={"a": 1},
        extra_keywords=["k"],
        tags=["1", "2", "3"],
        usage_count=1,
        max_usage=1,
    )
    values = features.feature_values(data)
    assert values["text_sim"] == 1.0 and values["visual_sim"] == 0.0 and values["bm25_norm"] == 0.4
    assert values["semantic_sim"] == 1.0
    assert values["field_exact"] == 1.0 and values["quality"] == 1.0
    assert values["freshness"] == 1.0 and values["usage"] == 1.0

    missing = features.feature_values(_input(text_sim=None, visual_sim=None, bm25_norm=None))
    assert missing["text_sim"] is None and missing["visual_sim"] is None and missing["bm25_norm"] is None
    assert missing["semantic_sim"] is None
    assert features.semantic_similarity(0.584, None) == 0.584
    assert features.semantic_similarity(None, 0.4, 1.5) == pytest.approx(0.6)
    assert features.semantic_similarity(0.7, 0.3, 1.5) == 0.7
    assert features.semantic_similarity(None, None) is None
    assert features.visual_semantic_gain("chinese-clip-vit-b16") == 1.5
    assert features.visual_semantic_gain("custom-image") == 1.0
    visual_only = score_candidate(
        _input(text_sim=None, visual_sim=0.5, visual_gain=1.5, text_temp_missing=True),
        {"semantic_sim": 1.0},
    )
    assert visual_only == pytest.approx(0.75)
    both_missing = score_candidate(
        _input(text_sim=None, visual_sim=None, text_temp_missing=True),
        {"semantic_sim": 1.0},
    )
    assert both_missing == 0.0
    weights = {"text_sim": 1.0, "visual_sim": 1.0}
    assert score_candidate(_input(text_sim=0.8, visual_sim=None), weights) == pytest.approx(0.4)
    temporary = _input(text_sim=0.8, visual_sim=None, visual_temp_missing=True)
    assert score_candidate(temporary, weights) == pytest.approx(0.8)
    temporary_text = _input(text_sim=None, visual_sim=0.8, text_temp_missing=True)
    assert score_candidate(temporary_text, weights) == pytest.approx(0.8)
    assert score_candidate(_input(text_sim=0.8, visual_sim=0.2), weights) == pytest.approx(0.5)
    assert score_candidate(_input(text_sim=None, visual_sim=None), weights) == 0.0
    assert score_candidate(_input(), {"nope": 1.0}) == 0.0
    full_score = score_candidate(_input(text_sim=0.8, visual_sim=0.2, bm25_norm=0.5))
    assert 0.0 <= full_score <= 1.0


def test_structural_missing_does_not_boost_audio_over_video() -> None:
    weights = {"tag_coverage": 0.10, "text_sim": 0.33, "visual_sim": 0.23}
    audio = score_candidate(_input(text_sim=0.496, visual_sim=None), weights)
    video = score_candidate(_input(text_sim=0.531, visual_sim=0.403), weights)
    assert audio == pytest.approx(0.33 * 0.496 / 0.66)
    assert video > audio


def test_semantic_block_uses_calibrated_visual_gain_without_double_counting() -> None:
    piano_audio = score_candidate(_input(text_sim=0.721, visual_sim=None))
    forest_video = score_candidate(_input(text_sim=0.514, visual_sim=0.419, visual_gain=1.5))
    assert piano_audio > forest_video
    city_video = score_candidate(_input(text_sim=0.531, visual_sim=0.403, visual_gain=1.5))
    city_audio = score_candidate(_input(text_sim=0.584, visual_sim=None))
    assert city_video > city_audio


def test_tokenize_and_tag_route_ordering_and_limit() -> None:
    assert tokenize_query(" 海边，日落 晚霞；海边 ") == ["海边", "日落", "晚霞"]
    assert tokenize_query("   ") == []
    first = _row("as_aaaaaaaaaaaa", caption="一", extra_keywords=["海边"])
    second = _row("as_bbbbbbbbbbbb", caption="二", extra_keywords=["海边", "日落"])
    third = _row("as_cccccccccccc", caption="三")
    tags_map = {"as_bbbbbbbbbbbb": ["海边"], "as_cccccccccccc": ["海边"]}
    result = tag_route([first, second, third], tags_map, "海边日落", ["海边", "日落"])
    assert isinstance(result, TagRouteResult)
    assert result.ids[0] == "as_bbbbbbbbbbbb"
    assert set(result.ids) == {"as_bbbbbbbbbbbb", "as_aaaaaaaaaaaa", "as_cccccccccccc"}
    assert result.details["as_bbbbbbbbbbbb"] == (["海边"], ["海边", "日落"])
    limited = tag_route([first, second, third], tags_map, "海边日落", ["海边", "日落"], k=1)
    assert len(limited.ids) == 1
    assert tag_route([first], tags_map, "", []) == TagRouteResult((), {})
    # 并列分数按 asset_id 升序
    tie_a = _row("as_111111111111", extra_keywords=["海边"])
    tie_b = _row("as_222222222222", extra_keywords=["海边"])
    tied = tag_route([tie_b, tie_a], {}, "海边", ["海边"])
    assert list(tied.ids) == ["as_111111111111", "as_222222222222"]
    unmatched = _row("as_dddddddddddd", caption="四", extra_keywords=["无关"])
    assert unmatched.asset_id not in tag_route([unmatched], {}, "海边", ["海边"]).ids


def test_fulltext_route_empty_inputs() -> None:
    assert fulltext_route(None, [], {}, ["海边"]) == routes.FulltextRouteResult((), {}, {})  # type: ignore[arg-type]
    assert fulltext_route(None, [_row("as_aaaaaaaaaaaa")], {}, []) == routes.FulltextRouteResult((), {}, {})  # type: ignore[arg-type]


def test_fulltext_route_legacy_ranks_verifies_and_index_filters(tmp_path: Any) -> None:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        stamp = utc_now_iso()
        for asset_id, caption in (
            ("as_aaaaaaaaaaaa", "海边日落风景"),
            ("as_bbbbbbbbbbbb", "海边日落人像"),
            ("as_cccccccccccc", "无边落木"),
            ("as_dddddddddddd", "其他风景"),
        ):
            conn.execute(
                "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, caption, status, "
                "created_at, updated_at) VALUES(?, ?, ?, 'image', ?, 'active', ?, ?)",
                (asset_id, f"images/2026/12/{asset_id}.png", asset_id[-1] * 64, caption, stamp, stamp),
            )
            row = get_asset_row(conn, asset_id)
            assert row is not None
            insert_fts_row(conn, row, [])
        conn.commit()
        rows = [
            _row("as_aaaaaaaaaaaa", caption="海边日落风景"),
            _row("as_bbbbbbbbbbbb", caption="内容不含查询词"),
        ]
        long_result = fulltext_route(conn, rows, {}, ["海边日落"], k=5)
        assert long_result.ids == ("as_aaaaaaaaaaaa",)
        assert long_result.details == {"as_aaaaaaaaaaaa": ["海边日落"]}
        assert long_result.bm25_raw == {}
        assert fulltext_route_index(conn, None, ["海边日落"], k=5).bm25_raw
        short_allowed = fulltext_route_index(conn, {"as_aaaaaaaaaaaa", "as_bbbbbbbbbbbb"}, ["海边"], k=5)
        assert short_allowed.ids and set(short_allowed.ids) <= {"as_aaaaaaaaaaaa", "as_bbbbbbbbbbbb"}
        excluded = fulltext_route_index(
            conn, None, ["海边"], excluded_ids={"as_aaaaaaaaaaaa", "as_bbbbbbbbbbbb", "as_cccccccccccc"}, k=5
        )
        assert excluded.ids == ()
        assert fulltext_route_index(conn, set(), ["海边"]).ids == ()
        assert fulltext_route_index(conn, None, []).ids == ()
    finally:
        conn.close()


def test_fulltext_route_index_applies_hard_filter_before_limit(tmp_path: Any) -> None:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        stamp = utc_now_iso()
        rows = (
            ("as_aaaaaaaaaaaa", "archived", "海边日落"),
            ("as_bbbbbbbbbbbb", "archived", "海边日落"),
            ("as_cccccccccccc", "active", "海边日落 编号 abcdef"),
            ("as_dddddddddddd", "archived", "晚霞"),
            ("as_eeeeeeeeeeee", "archived", "晚霞"),
            ("as_ffffffffffff", "active", "晚霞 编号 xyz"),
        )
        for asset_id, status, caption in rows:
            conn.execute(
                "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, caption, status, "
                "created_at, updated_at) VALUES(?, ?, ?, 'image', ?, ?, ?, ?)",
                (asset_id, f"images/2026/12/{asset_id}.png", asset_id[-1] * 64, caption, status, stamp, stamp),
            )
            asset_row = get_asset_row(conn, asset_id)
            assert asset_row is not None
            insert_fts_row(conn, asset_row, [])
        conn.commit()
        filter_sql, filter_params = candidate_filter_sql(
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
        long_hit = fulltext_route_index(
            conn,
            None,
            ["海边日落"],
            k=1,
            excluded_ids={"as_aaaaaaaaaaaa", "as_bbbbbbbbbbbb"},
            filter_sql=filter_sql,
            filter_params=filter_params,
        )
        assert long_hit.ids == ("as_cccccccccccc",)
        short_hit = fulltext_route_index(
            conn,
            None,
            ["晚霞"],
            k=1,
            excluded_ids={"as_dddddddddddd", "as_eeeeeeeeeeee"},
            filter_sql=filter_sql,
            filter_params=filter_params,
        )
        assert short_hit.ids == ("as_ffffffffffff",)
    finally:
        conn.close()


def test_tag_route_and_exact_match_fold_query_case() -> None:
    row = _row("as_aaaaaaaaaaaa", caption="Cosplay 合集", extra_keywords=["Cosplay"])
    tags_map = {"as_aaaaaaaaaaaa": ["cosplay"]}
    result = tag_route([row], tags_map, "Cosplay", ["Cosplay"])
    assert result.ids == ("as_aaaaaaaaaaaa",)
    assert result.details["as_aaaaaaaaaaaa"] == (["cosplay"], ["Cosplay"])
    assert routes.tag_match_details(["cosplay"], ["cosplay"], "Cosplay", ["Cosplay"]) == (["cosplay"], ["cosplay"])
    assert tag_coverage(["cosplay"], [], "Cosplay", ["Cosplay"]) == 1.0
    assert tag_coverage([], ["cosplay"], "COSPLAY", ["COSPLAY"]) == 0.5
    assert exact_match_score("cosplay", [], {}, "Cosplay") == (1.0, "caption")
    assert exact_match_score("Cosplay 场景", [], {}, "COSPLAY")[0] == pytest.approx(0.8 * 7 / 10)


def test_tag_rank_substrings_exclusions_filters_and_long_query_fallback(tmp_path: Any) -> None:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        stamp = utc_now_iso()
        payloads = [
            ("as_aaaaaaaaaaaa", "active", ["海边"], ["晚霞"]),
            ("as_bbbbbbbbbbbb", "active", ["红色连衣裙"], []),
            ("as_cccccccccccc", "archived", ["长查询词"], []),
            ("as_dddddddddddd", "active", ["超长查询词尾缀"], ["关键词"]),
            ("as_eeeeeeeeeeee", "active", ["cosplay"], []),
        ]
        for asset_id, status, tags, keywords in payloads:
            conn.execute(
                "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, caption, extra_keywords_json, "
                "status, created_at, updated_at) VALUES(?, ?, ?, 'image', ?, ?, ?, ?, ?)",
                (
                    asset_id,
                    f"images/2026/12/{asset_id}.png",
                    asset_id[-1] * 64,
                    "测试",
                    json.dumps(keywords, ensure_ascii=False),
                    status,
                    stamp,
                    stamp,
                ),
            )
            for tag in tags:
                conn.execute(
                    "INSERT INTO asset_tags(asset_id, tag, created_at) VALUES(?, ?, ?)", (asset_id, tag, stamp)
                )
        conn.commit()

        def ranked(query: str, **extra: Any) -> dict[str, float]:
            rows = rank_tag_matches(
                conn,
                status="active",
                query_norm=query,
                terms=tokenize_query(query),
                tag_weight=constants.TAG_WEIGHT,
                keyword_weight=constants.KEYWORD_WEIGHT,
                k=12,
                **extra,
            )
            return dict(rows)

        assert ranked("海边日落晚霞", exclude_asset_ids=[]) == {"as_aaaaaaaaaaaa": 1.5}
        assert ranked("Cosplay", exclude_asset_ids=[]) == {"as_eeeeeeeeeeee": 2.0}
        assert ranked("连衣裙", exclude_asset_ids=[]) == {"as_bbbbbbbbbbbb": 1.0}
        long_query = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉超长查询词尾缀"
        assert ranked(long_query, exclude_asset_ids=["as_cccccccccccc"]) == {"as_dddddddddddd": 3.0}
        assert ranked("海边", exclude_asset_ids=["as_aaaaaaaaaaaa"]) == {}
        assert ranked("海边", include_tags=["海边"], exclude_asset_ids=None) == {"as_aaaaaaaaaaaa": 2.0}
        fallback_excludes = [f"as_x{index:08d}" for index in range(401)]
        assert ranked("尾缀", exclude_asset_ids=fallback_excludes) == {"as_dddddddddddd": 1.0}
    finally:
        conn.close()
