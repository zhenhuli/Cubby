"""相关度准入门槛单元测试（docs/05 §3.4–3.5）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from cubby_library.retrieval import constants
from cubby_library.retrieval.gate import (
    admitted_asset_ids,
    audio_text_relevance_floor,
    semantic_cutoff_allows,
    text_relevance_floor,
    visual_relevance_floor,
)
from cubby_library.storage.assets import ScoringRow


def _scoring_row(
    asset_id: str,
    caption: str = "无关标题",
    *,
    media_type: str = "image",
    description: str = "",
    extra_keywords: list[str] | None = None,
    attributes: dict[str, Any] | None = None,
) -> ScoringRow:
    return ScoringRow(
        asset_id=asset_id,
        media_type=media_type,
        caption=caption,
        description=description,
        extra_keywords=extra_keywords or [],
        attributes=attributes or {},
        transcript="",
        preview_key=None,
        created_at="2026-12-17T00:00:00Z",
    )


def _admitted(
    rows: list[ScoringRow],
    *,
    query_norm: str,
    terms: list[str],
    tags_map: Mapping[str, list[str]] | None = None,
    tag_ids: list[str] | None = None,
    fulltext_ids: list[str] | None = None,
    text_scores: Mapping[str, float] | None = None,
    visual_scores: Mapping[str, float] | None = None,
    text_floor: float = 0.44,
    visual_floor: float = 0.43,
) -> set[str]:
    return admitted_asset_ids(
        rows,
        query_norm=query_norm,
        terms=terms,
        tags_map=tags_map or {},
        tag_ids=tag_ids or [],
        fulltext_ids=fulltext_ids or [],
        text_scores=text_scores or {},
        visual_scores=visual_scores or {},
        text_floor=text_floor,
        visual_floor=visual_floor,
    )


def test_relevance_floors_use_model_mapping_with_default() -> None:
    assert text_relevance_floor("bge-small-zh-v1.5") == constants.TEXT_RELEVANCE_FLOORS["bge-small-zh-v1.5"]
    assert text_relevance_floor("custom-text") == constants.DEFAULT_TEXT_RELEVANCE_FLOOR
    assert visual_relevance_floor("chinese-clip-vit-b16") == constants.VISUAL_RELEVANCE_FLOORS["chinese-clip-vit-b16"]
    assert visual_relevance_floor("custom-image") == constants.DEFAULT_VISUAL_RELEVANCE_FLOOR


def test_gate_admits_strong_lexical_hits_and_semantic_scores_above_floor() -> None:
    rows = [
        _scoring_row("a"),
        _scoring_row("b", caption="窗外有一只猫咪"),
        _scoring_row("c"),
        _scoring_row("d"),
        _scoring_row("e"),
        _scoring_row("f"),
        _scoring_row("g", caption="猫咪"),
    ]
    admitted = _admitted(
        rows,
        query_norm="猫咪",
        terms=["猫咪"],
        tags_map={"a": ["猫咪"]},
        tag_ids=["a"],
        fulltext_ids=["b"],
        text_scores={"c": 0.44, "d": 0.439},
        visual_scores={"e": 0.43, "f": 0.429},
    )
    assert admitted == {"a", "b", "c", "e", "g"}


def test_gate_rejects_weak_partial_lexical_hits() -> None:
    rows = [
        _scoring_row("weak_tag", caption="城市街道"),
        _scoring_row("weak_fulltext", description="城市街道"),
        _scoring_row("weak_exact", extra_keywords=["阳光"]),
        _scoring_row("strong_fulltext", description="城市 马拉松"),
    ]
    admitted = _admitted(
        rows,
        query_norm="城市 马拉松 比赛",
        terms=["城市", "马拉松", "比赛"],
        tags_map={"weak_tag": ["城市"]},
        tag_ids=["weak_tag"],
        fulltext_ids=["weak_fulltext", "strong_fulltext"],
        text_scores={"weak_tag": 0.3, "weak_fulltext": 0.3, "weak_exact": 0.35, "strong_fulltext": 0.5},
        visual_scores={"weak_tag": 0.3, "weak_fulltext": 0.3, "weak_exact": 0.3},
    )
    # strong_fulltext 有部分覆盖 2/3 且有语义支撑（0.5 ≥ 0.44）故准入；若无语义支撑，D-099 下部分覆盖不予豁免
    assert admitted == {"strong_fulltext"}
    without_sem = _admitted(
        [_scoring_row("partial_only", description="城市 马拉松")],
        query_norm="城市 马拉松 比赛",
        terms=["城市", "马拉松", "比赛"],
        fulltext_ids=["partial_only"],
        text_scores={"partial_only": 0.3},
    )
    assert without_sem == set()

    long_query_admitted = _admitted(
        [_scoring_row("short_keyword", extra_keywords=["阳光"])],
        query_norm="早上阳光照在海面上",
        terms=["早上阳光照在海面上"],
        text_scores={"short_keyword": 0.35},
        visual_scores={"short_keyword": 0.3},
    )
    assert long_query_admitted == set()


def test_audio_text_floor_requires_higher_semantic_confidence() -> None:
    assert audio_text_relevance_floor("bge-small-zh-v1.5") == constants.AUDIO_TEXT_RELEVANCE_FLOORS["bge-small-zh-v1.5"]
    assert audio_text_relevance_floor("custom-text") == constants.DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR
    rows = [
        _scoring_row("audio_low", media_type="audio"),
        _scoring_row("audio_high", media_type="audio"),
        _scoring_row("image_low", media_type="image"),
    ]
    admitted = admitted_asset_ids(
        rows,
        query_norm="打字机声音",
        terms=["打字机", "声音"],
        tags_map={},
        tag_ids=[],
        fulltext_ids=[],
        text_scores={"audio_low": 0.58, "audio_high": 0.59, "image_low": 0.58},
        visual_scores={},
        text_floor=0.51,
        visual_floor=0.44,
        audio_text_floor=0.59,
    )
    assert admitted == {"audio_high", "image_low"}


def test_semantic_cutoff_keeps_lexical_exempt_and_prunes_weak_semantic() -> None:
    assert semantic_cutoff_allows("tag_coverage", 0.1, 0.9) is True
    assert semantic_cutoff_allows("fulltext_coverage", None, 0.9) is True
    assert semantic_cutoff_allows("field_exact", 0.1, 0.9) is True
    assert semantic_cutoff_allows("text_sim", 0.1, 0.9) is True
    assert semantic_cutoff_allows("visual_sim", 0.9 * constants.SEMANTIC_RELATIVE_CUTOFF, 0.9) is True
    assert semantic_cutoff_allows("visual_sim", 0.9 * constants.SEMANTIC_RELATIVE_CUTOFF - 1e-6, 0.9) is False
    assert semantic_cutoff_allows("visual_sim", None, 0.9) is True
