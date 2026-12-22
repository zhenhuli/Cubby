"""入库质量软提示纯函数测试（D-096）。"""

from __future__ import annotations

from cubby_library.services.asset_quality import DESCRIPTION_SOFT_MIN, TAGS_SOFT_MIN, quality_warnings


def _complete_asset(**overrides: object) -> dict[str, object]:
    asset: dict[str, object] = {
        "description": "描述很充分" * (DESCRIPTION_SOFT_MIN // 5),
        "tags": ["机器人", "科技", "素材"],
        "extra_keywords": ["智能机器人", "机械臂"],
        "attributes": {"主体": "机器人"},
    }
    asset.update(overrides)
    return asset


def test_complete_asset_has_no_warnings() -> None:
    assert quality_warnings(_complete_asset()) == []


def test_short_or_missing_fields_emit_codes_in_order() -> None:
    warnings = quality_warnings({"description": "短描述", "tags": ["只有一个"], "extra_keywords": [], "attributes": {}})
    assert [item["code"] for item in warnings] == [
        "description_short",
        "few_tags",
        "no_extra_keywords",
        "no_attributes",
    ]
    assert [item["field"] for item in warnings] == ["description", "tags", "extra_keywords", "attributes"]
    for item in warnings:
        assert set(item) == {"code", "field", "message", "hint"}
        assert item["message"] and item["hint"]


def test_threshold_boundaries_and_invalid_types() -> None:
    at_limit = _complete_asset(description="字" * DESCRIPTION_SOFT_MIN, tags=["类别"] * TAGS_SOFT_MIN)
    assert quality_warnings(at_limit) == []
    below = _complete_asset(
        description="字" * (DESCRIPTION_SOFT_MIN - 1),
        tags=["类别"] * (TAGS_SOFT_MIN - 1),
        extra_keywords="不是数组",
        attributes=["不是对象"],
    )
    assert [item["code"] for item in quality_warnings(below)] == [
        "description_short",
        "few_tags",
        "no_extra_keywords",
        "no_attributes",
    ]
