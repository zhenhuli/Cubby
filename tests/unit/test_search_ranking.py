"""查询重排辅助函数单元测试（docs/05 §3.4）。"""

from __future__ import annotations

from cubby_library.retrieval.routes import FulltextRouteResult
from cubby_library.services.search_ranking import bm25_normalized
from cubby_library.storage.assets import ScoringRow


def _row(asset_id: str, *, description: str = "", extra_keywords: list[str] | None = None) -> ScoringRow:
    return ScoringRow(
        asset_id=asset_id,
        media_type="audio",
        caption="",
        description=description,
        extra_keywords=extra_keywords or [],
        attributes={},
        transcript="",
        preview_key=None,
        created_at="2026-12-17T00:00:00Z",
    )


def test_bm25_norm_scales_by_matched_query_term_coverage() -> None:
    result = FulltextRouteResult(
        ids=("audio", "video"),
        details={},
        bm25_raw={"audio": -4.0, "video": -6.0},
    )
    rows = {
        "audio": _row("audio", description="适合旅行 vlog", extra_keywords=["vlog配乐"]),
        "video": _row("video", description="城市夜景"),
    }
    normalized = bm25_normalized(
        result,
        rows,
        {"audio": ["旅行"], "video": ["城市"]},
        ("适合城市旅游", "vlog", "的视频素材"),
    )
    assert normalized["audio"] == 1 / 9
    assert normalized["video"] == 0.0


def test_bm25_norm_full_coverage_keeps_minmax_range() -> None:
    result = FulltextRouteResult(
        ids=("a", "b"),
        details={},
        bm25_raw={"a": -2.0, "b": -4.0},
    )
    rows = {"a": _row("a", description="窗台猫咪"), "b": _row("b", description="城市夜景")}
    normalized = bm25_normalized(result, rows, {}, ("猫咪",))
    assert normalized["a"] == 1.0
    assert normalized["b"] == 0.0
