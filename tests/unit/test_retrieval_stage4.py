"""阶段 4 单元测试：RRF、重排特征与标签路（docs/05 §3）。"""

from __future__ import annotations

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
from cubby_library.retrieval.routes import TagRouteResult, fulltext_route, tag_route, tokenize_query
from cubby_library.storage.assets import AssetRow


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
    assert tag_coverage(["海边"], [], "海边日落", ["海边日落"]) == 1.0
    assert math.isclose(tag_coverage(["海边"], ["日落"], "海边日落", ["海边", "日落"]), 0.75)
    assert tag_coverage([], ["日落"], "日落", ["日落"]) == 0.5
    assert tag_coverage(["无关"], [], "海边", ["海边"]) == 0.0
    assert tag_coverage(["海边"], [], "海边", []) == 0.0
    assert exact_match_score("海边 日落", [], {}, "海边 日落") == (1.0, "caption")
    assert exact_match_score("这里是海边日落风景", [], {}, "海边日落")[0] == 0.8
    assert exact_match_score("标题", ["海边日落"], {}, "海边日落") == (0.7, "extra_keywords")
    assert exact_match_score("标题", [], {"地点": "海边日落海岸"}, "海边日落") == (0.5, "attributes")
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


def test_feature_values_missing_and_renormalized_score() -> None:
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
    assert values["field_exact"] == 1.0 and values["quality"] == 1.0
    assert values["freshness"] == 1.0 and values["usage"] == 1.0

    missing = features.feature_values(_input(text_sim=None, visual_sim=None, bm25_norm=None))
    assert missing["text_sim"] is None and missing["visual_sim"] is None and missing["bm25_norm"] is None
    weights = {"text_sim": 1.0, "visual_sim": 1.0}
    assert score_candidate(_input(text_sim=0.8, visual_sim=None), weights) == pytest.approx(0.8)
    assert score_candidate(_input(text_sim=0.8, visual_sim=0.2), weights) == pytest.approx(0.5)
    assert score_candidate(_input(text_sim=None, visual_sim=None), weights) == 0.0
    assert score_candidate(_input(), {"nope": 1.0}) == 0.0
    full_score = score_candidate(_input(text_sim=0.8, visual_sim=0.2, bm25_norm=0.5))
    assert 0.0 <= full_score <= 1.0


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


def test_fulltext_route_empty_inputs() -> None:
    assert fulltext_route(None, [], {}, ["海边"]) == routes.FulltextRouteResult((), {}, {})  # type: ignore[arg-type]
    assert fulltext_route(None, [_row("as_aaaaaaaaaaaa")], {}, []) == routes.FulltextRouteResult((), {}, {})  # type: ignore[arg-type]
