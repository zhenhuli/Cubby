"""检索诊断明细单元测试（阶段 3：门槛证据、重排分解、真实检索诊断接口）。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from cubby_library.auth.principal import host_principal
from cubby_library.retrieval import constants
from cubby_library.retrieval.features import (
    FeatureInput,
    explain_candidate,
    score_candidate,
)
from cubby_library.retrieval.gate import AdmissionEvidence, admission_evidence
from cubby_library.services.search_diagnostics import empty_query_diagnostics
from cubby_library.storage.assets import ScoringRow
from tests.helpers import create_image, harness, image_bytes, make_home

NOW = datetime(2026, 12, 21, 8, 0, 0, tzinfo=UTC)


def _feature_input(**overrides: Any) -> FeatureInput:
    base: dict[str, Any] = {
        "media_type": "image",
        "caption": "窗台上的橘猫",
        "extra_keywords": ["猫咪"],
        "attributes": {"主体": "猫"},
        "transcript": "",
        "preview_key": None,
        "tags": ["橘猫", "窗台"],
        "created_at": "2026-12-20T08:00:00Z",
        "query_norm": "橘猫",
        "terms": ["橘猫"],
        "text_sim": 0.62,
        "visual_sim": 0.52,
        "bm25_norm": 0.5,
        "visual_gain": 1.5,
        "usage_count": 3,
        "max_usage": 6,
        "now": NOW,
    }
    base.update(overrides)
    return FeatureInput(**base)


def test_explain_candidate_matches_score_and_contributions_sum() -> None:
    data = _feature_input()
    detail = explain_candidate(data)
    assert detail.score == pytest.approx(score_candidate(data), abs=1e-12)
    assert detail.total_weight == pytest.approx(sum(constants.RERANK_WEIGHTS.values()), abs=1e-12)
    assert sum(line.contribution for line in detail.lines.values()) == pytest.approx(detail.score, abs=1e-9)
    assert sum(line.weight_share for line in detail.lines.values()) == pytest.approx(1.0, abs=1e-9)
    assert detail.lines["semantic_sim"].value == pytest.approx(0.78, abs=1e-9)
    assert detail.lines["tag_coverage"].value == pytest.approx(1.0, abs=1e-9)
    payload = detail.to_dict()
    assert payload["score"] == pytest.approx(detail.score, abs=1e-6)
    assert set(payload["lines"]) == set(constants.RERANK_WEIGHTS)


def test_explain_candidate_temporary_missing_excludes_weight_from_denominator() -> None:
    data = _feature_input(text_sim=None, visual_sim=None, text_temp_missing=True)
    detail = explain_candidate(data)
    semantic = detail.lines["semantic_sim"]
    assert semantic.status == "temporary_missing"
    assert semantic.weight_share == 0.0
    assert semantic.contribution == 0.0
    expected_total = sum(constants.RERANK_WEIGHTS.values()) - constants.RERANK_WEIGHTS["semantic_sim"]
    assert detail.total_weight == pytest.approx(expected_total, abs=1e-12)
    assert sum(line.contribution for line in detail.lines.values()) == pytest.approx(detail.score, abs=1e-9)
    assert detail.score == pytest.approx(score_candidate(data), abs=1e-12)


def test_explain_candidate_structural_missing_counts_zero_in_denominator() -> None:
    data = _feature_input(text_sim=None, visual_sim=None)
    detail = explain_candidate(data)
    semantic = detail.lines["semantic_sim"]
    assert semantic.status == "structural_missing"
    assert semantic.value is None
    assert semantic.effective_value == 0.0
    assert semantic.contribution == 0.0
    assert detail.total_weight == pytest.approx(sum(constants.RERANK_WEIGHTS.values()), abs=1e-12)
    assert detail.to_dict()["lines"]["semantic_sim"]["status"] == "structural_missing"


def _row(asset_id: str = "a1", **overrides: Any) -> ScoringRow:
    base: dict[str, Any] = {
        "asset_id": asset_id,
        "media_type": "image",
        "caption": "窗台上的橘猫",
        "description": "一只橘猫在窗台晒太阳",
        "extra_keywords": [],
        "attributes": {},
        "transcript": "",
        "preview_key": None,
        "created_at": "2026-12-20T08:00:00Z",
    }
    base.update(overrides)
    return ScoringRow(**base)


def test_admission_evidence_priority_and_floors() -> None:
    row = _row()
    exact = admission_evidence(
        row,
        query_norm="窗台上的橘猫",
        terms=["窗台上的橘猫"],
        tags=[],
        tag_hit=False,
        fulltext_hit=False,
        text_score=0.3,
        visual_score=0.1,
        text_floor=0.48,
        visual_floor=0.43,
    )
    assert exact.admitted and exact.matched_by == "field_exact"
    assert (
        exact.text_floor == 0.48
        and exact.visual_floor == 0.43
        and exact.lexical_floor == constants.LEXICAL_COVERAGE_FLOOR
    )
    payload = exact.to_dict()
    assert payload["matched_by"] == "field_exact" and payload["admitted"] is True

    rejected = admission_evidence(
        _row(caption="蓝色桌面", description="普通桌面"),
        query_norm="鲸鱼跃出海面",
        terms=["鲸鱼", "跃出", "海面"],
        tags=[],
        tag_hit=False,
        fulltext_hit=False,
        text_score=0.47,
        visual_score=0.42,
        text_floor=0.48,
        visual_floor=0.43,
    )
    assert rejected.admitted is False and rejected.matched_by is None
    assert rejected.to_dict()["text_sim"] == 0.47

    visual = admission_evidence(
        _row(caption="蓝色桌面", description="普通桌面"),
        query_norm="蓝色",
        terms=["蓝色"],
        tags=[],
        tag_hit=False,
        fulltext_hit=False,
        text_score=0.1,
        visual_score=0.45,
        text_floor=0.48,
        visual_floor=0.43,
    )
    assert visual.admitted and visual.matched_by == "visual_sim"
    assert isinstance(visual, AdmissionEvidence)


def test_admission_evidence_lexical_coverage_floor_blocks_short_term_bypass() -> None:
    evidence = admission_evidence(
        _row(caption="城市夜景", description="普通城市街景照片"),
        query_norm="城市马拉松比赛",
        terms=["城市", "马拉松", "比赛"],
        tags=[],
        tag_hit=False,
        fulltext_hit=True,
        text_score=0.2,
        visual_score=0.2,
        text_floor=0.48,
        visual_floor=0.43,
    )
    assert evidence.fulltext_coverage < constants.LEXICAL_COVERAGE_FLOOR
    assert evidence.admitted is False


def test_empty_query_diagnostics_shape() -> None:
    payload = empty_query_diagnostics()
    assert payload["empty_query"] is True
    assert payload["candidates"] == {} and payload["candidate_count"] == 0


def test_search_with_diagnostics_returns_internal_breakdown_without_leaking(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        cat = create_image(
            main,
            files,
            caption="窗台上的橘猫",
            description="一只橘猫趴在窗台上晒太阳的足够长描述文字",
            tags=["橘猫", "窗台"],
        )["asset"]
        create_image(
            main,
            files,
            data=image_bytes(color=(20, 40, 220)),
            caption="蓝色桌面静物",
            description="一张蓝色桌面静物摄影的足够长描述文字内容",
            tags=["桌面"],
        )
        assert ctx.services.vectors.wait_idle(5.0)
        principal = host_principal()
        response, diagnostics = ctx.services.search.search_with_diagnostics(principal, {"query": "橘猫", "limit": 5})
        assert response["items"] and response["items"][0]["asset_id"] == cat["asset_id"]
        assert "diagnostics" not in response
        assert diagnostics["query"] == "橘猫"
        assert diagnostics["candidate_count"] >= 1
        assert any(candidate["admitted"] for candidate in diagnostics["candidates"].values())
        for candidate in diagnostics["candidates"].values():
            assert "gate" in candidate and "features" in candidate
            if candidate["admitted"]:
                assert candidate["final_rank"] is not None
                assert candidate["features"]["lines"]
        plain = ctx.services.search.search(principal, {"query": "橘猫", "limit": 5})
        assert "diagnostics" not in plain
        assert plain["items"][0]["asset_id"] == cat["asset_id"]
