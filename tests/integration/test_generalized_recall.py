"""泛化召回集成测试（D-096）：入库质量软提示与零命中弱相关参考。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from cubby_library.embedding.provider import EncoderSet
from tests.helpers import create_audio, create_image, harness, image_bytes, make_home, tool_ok

FloatArray = NDArray[np.float32]


def _vec3(values: tuple[float, float, float]) -> FloatArray:
    return np.array(values, dtype=np.float32)


def _unit2(cosine: float) -> FloatArray:
    return _vec3((cosine, math.sqrt(max(0.0, 1.0 - cosine * cosine)), 0.0))


class _WeakText:
    model_name = "bge-small-zh-v1.5"
    QUERY = "小镇街头"

    def encode_texts(self, texts: list[str]) -> FloatArray:
        rows: list[FloatArray] = []
        for text in texts:
            if text == self.QUERY:
                rows.append(_unit2(1.0))
            elif "文本近邻" in text:
                rows.append(_unit2(0.50))
            elif "视觉近邻" in text:
                rows.append(_unit2(0.20))
            else:
                rows.append(_vec3((0.0, 0.0, 1.0)))
        return np.stack(rows, axis=0).astype(np.float32)


class _WeakImage:
    model_name = "chinese-clip-vit-b16"

    def encode_texts(self, texts: list[str]) -> FloatArray:
        return np.stack(
            [_unit2(0.43) if text == _WeakText.QUERY else _vec3((0.0, 0.0, 1.0)) for text in texts],
            axis=0,
        ).astype(np.float32)

    def encode_images(self, images: list[Any]) -> FloatArray:
        rows: list[FloatArray] = []
        for image in images:
            mean = image.convert("RGB").resize((1, 1)).getpixel((0, 0))
            rows.append(_vec3((1.0, 0.0, 0.0)) if mean[0] >= mean[2] else _vec3((0.0, 0.0, 1.0)))
        return np.stack(rows, axis=0).astype(np.float32)


def test_quality_warnings_on_create_duplicate_update_and_absent_on_get(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, start_worker=False, start_maintenance=False) as (_ctx, main, files):
        created = create_image(
            main,
            files,
            caption="机器人巡检",
            description="这是一段偏短的描述，用来触发质量提示但不阻断正常入库流程。",
            tags=["机器人"],
            extra_keywords=[],
            attributes={},
        )
        assert [item["code"] for item in created["quality_warnings"]] == [
            "description_short",
            "few_tags",
            "no_extra_keywords",
            "no_attributes",
        ]
        asset_id = created["asset"]["asset_id"]
        assert "quality_warnings" not in tool_ok(main, "get_asset", {"asset_id": asset_id})

        duplicate = create_image(
            main,
            files,
            caption="机器人巡检重复",
            description="这是一段偏短的描述，用来触发质量提示但不阻断正常入库流程。",
            tags=["机器人"],
            extra_keywords=[],
            attributes={},
        )
        assert duplicate["duplicate"] is True
        assert [item["code"] for item in duplicate["quality_warnings"]] == [
            "description_short",
            "few_tags",
            "no_extra_keywords",
            "no_attributes",
        ]

        enriched = tool_ok(
            main,
            "update_asset",
            {
                "asset_id": asset_id,
                "description": (
                    "画面主体是一台白色人形机器人，属于机器人、科技与工业素材；常见说法包括智能机器人、机械臂、"
                    "自动化与未来科技，场景为工厂车间巡检，动作是行走与检测，可用于科技展示和科普说明。"
                )
                * 2,
                "tags": ["机器人", "科技", "工业"],
                "extra_keywords": ["智能机器人", "机械臂", "自动化"],
                "attributes": {"主体": "机器人", "场景": "工厂"},
            },
        )
        assert enriched["asset_id"] == asset_id
        assert enriched["quality_warnings"] == []
        assert "quality_warnings" not in tool_ok(main, "get_asset", {"asset_id": asset_id})


def test_zero_hit_returns_separate_weak_items_and_respects_hard_filters(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    encoders = EncoderSet(text=_WeakText(), image=_WeakImage())
    with harness(home, encoders=encoders) as (ctx, main, files):
        text_near = create_image(
            main,
            files,
            data=image_bytes(color=(30, 60, 220)),
            caption="文本近邻候选",
            description="一段足够长的普通素材描述文字，用于满足长度要求并观察弱相关参考。",
            tags=["静物", "素材"],
            extra_keywords=["示例"],
            attributes={"说明": "测试"},
        )["asset"]["asset_id"]
        visual_near = create_image(
            main,
            files,
            data=image_bytes(color=(220, 40, 40)),
            caption="视觉近邻候选",
            description="一段足够长的普通素材描述文字，用于满足长度要求并观察弱相关参考。",
            tags=["静物", "素材"],
            extra_keywords=["示例"],
            attributes={"说明": "测试"},
        )["asset"]["asset_id"]
        create_image(
            main,
            files,
            data=image_bytes(color=(40, 200, 80)),
            caption="完全无关候选",
            description="一段足够长的普通素材描述文字，用于满足长度要求并观察弱相关参考。",
            tags=["静物", "素材"],
            extra_keywords=["示例"],
            attributes={"说明": "测试"},
        )
        assert ctx.services.vectors.wait_idle(5.0)

        result = tool_ok(main, "search_assets", {"query": "小镇街头"})
        assert result["items"] == []
        assert result["total"] == 0
        assert result["zero_hit"] is True
        weak_ids = [item["asset_id"] for item in result["weak_items"]]
        assert set(weak_ids) == {text_near, visual_near}
        assert len(weak_ids) <= 5
        assert "弱相关参考" in result["hint"]
        by_id = {item["asset_id"]: item for item in result["weak_items"]}
        assert by_id[text_near]["match_reason"]["text_sim"] == 0.5
        assert by_id[visual_near]["match_reason"]["visual_sim"] == 0.43

        hard_filtered = tool_ok(main, "search_assets", {"query": "小镇街头", "media_type": "audio"})
        assert hard_filtered["total"] == 0 and hard_filtered["weak_items"] == []
        tag_filtered = tool_ok(main, "search_assets", {"query": "小镇街头", "tags": ["不存在"]})
        assert tag_filtered["total"] == 0 and tag_filtered["weak_items"] == []
        empty_query = tool_ok(main, "search_assets", {"limit": 10})
        assert empty_query["weak_items"] == []
        assert empty_query["zero_hit_stage"] == "none"
        assert empty_query["stage_counts"]["admitted"] == empty_query["total"]
        assert empty_query["total"] == 3


def test_weak_items_absent_when_strict_hit_exists(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    encoders = EncoderSet(text=_WeakText(), image=_WeakImage())
    with harness(home, encoders=encoders) as (ctx, main, files):
        exact = create_image(
            main,
            files,
            data=image_bytes(color=(30, 60, 220)),
            caption="小镇街头",
            description="一段足够长的小镇街头描述文字，用于满足长度要求并验证严格命中。",
            tags=["风景", "素材"],
            extra_keywords=["小镇"],
            attributes={"场景": "街头"},
        )["asset"]["asset_id"]
        create_image(
            main,
            files,
            data=image_bytes(color=(220, 40, 40)),
            caption="视觉近邻候选",
            description="一段足够长的普通素材描述文字，用于满足长度要求并观察弱相关参考。",
            tags=["静物", "素材"],
            extra_keywords=["示例"],
            attributes={"说明": "测试"},
        )
        assert ctx.services.vectors.wait_idle(5.0)

        strict = tool_ok(main, "search_assets", {"query": "小镇街头"})
        assert strict["total"] >= 1
        assert exact in [item["asset_id"] for item in strict["items"]]
        assert strict["weak_items"] == []
        assert strict["zero_hit"] is False


def test_audio_query_weak_fallback_uses_audio_text_floor(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    encoders = EncoderSet(text=_WeakText(), image=_WeakImage())
    with harness(home, encoders=encoders) as (ctx, main, files):
        create_audio(
            main,
            files,
            "bgm",
            caption="文本近邻配乐",
            description="一段足够长的普通音频描述文字，用于满足长度要求并观察弱相关参考。",
            tags=["音乐", "素材"],
            extra_keywords=["示例"],
            attributes={"乐器": "钢琴"},
        )
        assert ctx.services.vectors.wait_idle(5.0)
        result = tool_ok(main, "search_assets", {"query": "小镇街头"})
        assert result["total"] == 0
        assert len(result["weak_items"]) == 1
        assert result["weak_items"][0]["media_type"] == "audio"
