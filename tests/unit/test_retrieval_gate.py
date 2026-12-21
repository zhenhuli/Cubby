"""相关度准入门槛单元测试（docs/05 §3.4–3.5）。"""

from __future__ import annotations

from cubby_library.retrieval import constants
from cubby_library.retrieval.gate import admitted_asset_ids, text_relevance_floor, visual_relevance_floor
from cubby_library.storage.assets import ScoringRow


def _scoring_row(asset_id: str, caption: str = "无关标题") -> ScoringRow:
    return ScoringRow(
        asset_id=asset_id,
        media_type="image",
        caption=caption,
        description="",
        extra_keywords=[],
        attributes={},
        transcript="",
        preview_key=None,
        created_at="2026-12-17T00:00:00Z",
    )


def test_relevance_floors_use_model_mapping_with_default() -> None:
    assert text_relevance_floor("bge-small-zh-v1.5") == constants.TEXT_RELEVANCE_FLOORS["bge-small-zh-v1.5"]
    assert text_relevance_floor("custom-text") == constants.DEFAULT_TEXT_RELEVANCE_FLOOR
    assert visual_relevance_floor("chinese-clip-vit-b16") == constants.VISUAL_RELEVANCE_FLOORS["chinese-clip-vit-b16"]
    assert visual_relevance_floor("custom-image") == constants.DEFAULT_VISUAL_RELEVANCE_FLOOR


def test_gate_admits_lexical_hits_and_semantic_scores_above_floor() -> None:
    rows = [
        _scoring_row("a"),
        _scoring_row("b"),
        _scoring_row("c"),
        _scoring_row("d"),
        _scoring_row("e"),
        _scoring_row("f", caption="窗台猫咪"),
    ]
    admitted = admitted_asset_ids(
        rows,
        query_norm="猫咪",
        tag_ids=["a"],
        fulltext_ids=["b"],
        text_scores={"c": 0.42, "d": 0.419},
        visual_scores={"d": 0.40, "e": 0.399},
        text_floor=0.42,
        visual_floor=0.40,
    )
    assert admitted == {"a", "b", "c", "d", "f"}
    assert "e" not in admitted
