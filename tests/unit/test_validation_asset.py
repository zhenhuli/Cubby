from __future__ import annotations

from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.validation.asset import (
    IMMUTABLE_FIELDS,
    WRITABLE_FIELDS,
    validate_asset_create,
    validate_asset_patch,
)
from cubby_library.validation.limits import ValidationLimits

DESCRIPTION = "一只橘猫坐在窗台上、阳光从左侧照进来、背景虚化、画面温暖安静。"
PREVIEW_KEY = "previews/2026/12/abcdef012345.jpg"
PROXY_KEY = "proxies/2026/12/abcdef012345.mp4"


def image_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "asset_key": "images/2026/12/abcdef012345.png",
        "media_type": "image",
        "caption": "  窗台上的橘猫  ",
        "description": DESCRIPTION,
        "tags": [" 猫 ", "Pet", "cat", "pet"],
        "extra_keywords": ["橘猫", "cat", "窗台"],
        "attributes": {"颜色": "橘色", "数量": 2},
        "batch_id": " batch-1 ",
    }
    payload.update(overrides)
    return payload


def video_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "asset_key": "videos/2026/12/abcdef012345.mp4",
        "media_type": "video",
        "caption": "海边日落延时",
        "description": DESCRIPTION,
        "tags": ["日落", "延时"],
        "technical": {"duration": 12.5, "width": 1920, "height": 1080},
        "preview_key": PREVIEW_KEY,
    }
    payload.update(overrides)
    return payload


def audio_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "asset_key": "audios/2026/12/abcdef012345.mp3",
        "media_type": "audio",
        "category": "bgm",
        "caption": "轻快钢琴背景乐",
        "description": DESCRIPTION,
        "tags": ["bgm", "钢琴"],
        "technical": {"duration": 30},
    }
    payload.update(overrides)
    return payload


def voice_payload(**overrides: Any) -> dict[str, Any]:
    payload = audio_payload(category="voice", tags=["voice"], transcript=" 大家好,欢迎收听。 ")
    payload.update(overrides)
    return payload


def _create_error(payload: Any, limits: ValidationLimits | None = None) -> CubbyError:
    with pytest.raises(CubbyError) as excinfo:
        validate_asset_create(payload, limits)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    errors = excinfo.value.details.get("errors")
    assert isinstance(errors, list) and errors
    return excinfo.value


def _patch_error(payload: Any, limits: ValidationLimits | None = None, **kwargs: Any) -> CubbyError:
    with pytest.raises(CubbyError) as excinfo:
        validate_asset_patch(payload, limits, **kwargs)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    errors = excinfo.value.details.get("errors")
    assert isinstance(errors, list) and errors
    return excinfo.value


def _has_error(error: CubbyError, field: str, code: str) -> bool:
    return any(item["field"] == field and item["code"] == code for item in error.details["errors"])


def test_constants_partition_fields() -> None:
    assert "caption" in WRITABLE_FIELDS
    assert "technical" in IMMUTABLE_FIELDS
    assert set(WRITABLE_FIELDS).isdisjoint(IMMUTABLE_FIELDS)


def test_create_image_normalizes_fields() -> None:
    payload = image_payload(
        caption="  窗台上的橘猫  ",
        description=f"  {DESCRIPTION}\t第二行  \n\n 第三行  ",
        preview_key="",
        proxy_key=None,
        file_hash="a" * 64,
    )
    result = validate_asset_create(payload)
    assert result["media_type"] == "image"
    assert result["category"] == ""
    assert result["caption"] == "窗台上的橘猫"
    assert result["description"].startswith(DESCRIPTION)
    assert result["description"].endswith("\n第三行")
    assert result["tags"] == ["猫", "pet", "cat"]
    assert result["extra_keywords"] == ["橘猫", "窗台"]
    assert result["attributes"] == {"颜色": "橘色", "数量": 2}
    assert result["transcript"] == ""
    assert result["technical"] == {}
    assert result["preview_key"] is None
    assert result["proxy_key"] is None
    assert result["batch_id"] == "batch-1"
    assert result["file_hash"] == "a" * 64


def test_create_image_allows_null_or_empty_resource_keys() -> None:
    for preview_key, proxy_key in ((None, None), ("", "")):
        payload = image_payload(preview_key=preview_key, proxy_key=proxy_key)
        result = validate_asset_create(payload)
        assert result["preview_key"] is None
        assert result["proxy_key"] is None


def test_create_video_defaults_category_and_keeps_technical() -> None:
    result = validate_asset_create(video_payload())
    assert result["category"] == "clip"
    assert result["technical"] == {"duration": 12.5, "width": 1920, "height": 1080}
    assert result["preview_key"] == PREVIEW_KEY
    assert result["proxy_key"] is None
    assert result["extra_keywords"] == []
    assert result["attributes"] == {}


def test_create_video_explicit_category_and_proxy() -> None:
    result = validate_asset_create(
        video_payload(category="raw", proxy_key=PROXY_KEY, transcript=" 对白原文 ", extra_keywords=["日落", "海边"])
    )
    assert result["category"] == "raw"
    assert result["proxy_key"] == PROXY_KEY
    assert result["transcript"] == "对白原文"
    assert result["extra_keywords"] == ["海边"]


def test_create_audio_bgm_and_sfx() -> None:
    bgm = validate_asset_create(audio_payload())
    assert bgm["category"] == "bgm"
    assert bgm["technical"] == {"duration": 30}
    assert bgm["transcript"] == ""
    sfx = validate_asset_create(
        audio_payload(category="sfx", preview_key=PREVIEW_KEY, proxy_key=PROXY_KEY, tags=["音效"])
    )
    assert sfx["category"] == "sfx"
    assert sfx["preview_key"] == PREVIEW_KEY
    assert sfx["proxy_key"] == PROXY_KEY


def test_create_audio_voice_requires_transcript() -> None:
    result = validate_asset_create(voice_payload())
    assert result["category"] == "voice"
    assert result["transcript"] == "大家好,欢迎收听。"
    error = _create_error(voice_payload(transcript="   "))
    assert _has_error(error, "transcript", "required")


@pytest.mark.parametrize(
    ("mutate", "field", "code"),
    [
        (lambda p: p.pop("asset_key"), "asset_key", "required"),
        (lambda p: p.pop("caption"), "caption", "required"),
        (lambda p: p.pop("description"), "description", "required"),
        (lambda p: p.pop("tags"), "tags", "required"),
        (lambda p: p.update({"owner": "someone"}), "owner", "unknown_field"),
        (lambda p: p.update({"technical": {"width": 10}}), "technical", "invalid"),
        (lambda p: p.update({"preview_key": PREVIEW_KEY}), "preview_key", "enum"),
        (lambda p: p.update({"proxy_key": PROXY_KEY}), "proxy_key", "enum"),
        (lambda p: p.update({"transcript": "x"}), "transcript", "enum"),
        (lambda p: p.update({"category": "clip"}), "category", "enum"),
        (lambda p: p.update({"asset_key": "videos/2026/12/abcdef012345.png"}), "asset_key", "pattern"),
        (lambda p: p.update({"caption": "a"}), "caption", "min_length"),
        (lambda p: p.update({"caption": "a" * 121}), "caption", "max_length"),
        (lambda p: p.update({"description": "too short"}), "description", "min_length"),
        (lambda p: p.update({"description": "d" * 4001}), "description", "max_length"),
        (lambda p: p.update({"tags": []}), "tags", "min_items"),
        (lambda p: p.update({"tags": [f"t{i}" for i in range(21)]}), "tags", "max_items"),
        (lambda p: p.update({"extra_keywords": [f"k{i}" for i in range(21)]}), "extra_keywords", "max_items"),
        (lambda p: p.update({"attributes": {f"k{i}": i for i in range(21)}}), "attributes", "max_properties"),
        (lambda p: p.update({"attributes": {"bad": [1, 2]}}), "attributes.bad", "type"),
        (lambda p: p.update({"batch_id": "b" * 65}), "batch_id", "max_length"),
        (lambda p: p.update({"file_hash": "ABC"}), "file_hash", "pattern"),
        (lambda p: p.update({"asset_key": "foo"}), "asset_key", "pattern"),
        (lambda p: p.update({"media_type": "text"}), "media_type", "enum"),
        (lambda p: p.update({"tags": "not-list"}), "tags", "type"),
    ],
)
def test_create_image_invalid(mutate: Any, field: str, code: str) -> None:
    payload = image_payload()
    mutate(payload)
    error = _create_error(payload)
    assert _has_error(error, field, code), error.details["errors"]


def test_create_tag_and_keyword_length_errors_from_schema() -> None:
    error = _create_error(image_payload(tags=["x" * 41]))
    assert any(item["code"] == "max_length" and item["field"].startswith("tags") for item in error.details["errors"])
    error = _create_error(image_payload(extra_keywords=["x" * 41]))
    assert any(
        item["code"] == "max_length" and item["field"].startswith("extra_keywords") for item in error.details["errors"]
    )


def test_create_attribute_key_too_long_from_schema() -> None:
    error = _create_error(image_payload(attributes={"k" * 41: "v"}))
    assert error.details["errors"]


@pytest.mark.parametrize(
    ("mutate", "field", "code"),
    [
        (lambda p: p.pop("preview_key"), "preview_key", "required"),
        (lambda p: p.update({"preview_key": None}), "preview_key", "type"),
        (lambda p: p.pop("technical"), "technical", "required"),
        (lambda p: p.update({"technical": {"duration": 12.5, "width": 1920}}), "technical.height", "required"),
        (
            lambda p: p.update({"technical": {"duration": 0, "width": 1920, "height": 1080}}),
            "technical.duration",
            "range",
        ),
        (
            lambda p: p.update({"technical": {"duration": 12.5, "width": 0, "height": 1080}}),
            "technical.width",
            "range",
        ),
        (
            lambda p: p.update({"technical": {"duration": 12.5, "width": 1920.5, "height": 1080}}),
            "technical.width",
            "type",
        ),
        (
            lambda p: p.update({"technical": {"duration": "12", "width": 1920, "height": 1080}}),
            "technical.duration",
            "type",
        ),
        (
            lambda p: p.update({"technical": {"duration": 12.5, "width": 1920, "height": 1080, "fps": 30}}),
            "technical.fps",
            "unknown_field",
        ),
        (
            lambda p: p.update({"technical": {"duration": True, "width": 1920, "height": 1080}}),
            "technical.duration",
            "type",
        ),
        (
            lambda p: p.update({"technical": {"duration": 12.5, "width": 1920, "height": 1080}, "category": "bgm"}),
            "category",
            "enum",
        ),
        (lambda p: p.update({"asset_key": "images/2026/12/abcdef012345.mp4"}), "asset_key", "pattern"),
        (lambda p: p.update({"preview_key": "bad"}), "preview_key", "pattern"),
        (lambda p: p.update({"proxy_key": "bad"}), "proxy_key", "pattern"),
        (lambda p: p.update({"transcript": "t" * 20001}), "transcript", "max_length"),
    ],
)
def test_create_video_invalid(mutate: Any, field: str, code: str) -> None:
    payload = video_payload()
    mutate(payload)
    error = _create_error(payload)
    assert _has_error(error, field, code), error.details["errors"]


def test_create_video_duration_precision_checked_by_python() -> None:
    error = _create_error(video_payload(technical={"duration": 1.234, "width": 1920, "height": 1080}))
    assert _has_error(error, "technical.duration", "range")


@pytest.mark.parametrize(
    ("mutate", "field", "code"),
    [
        (lambda p: p.pop("category"), "category", "required"),
        (lambda p: p.update({"category": "clip"}), "category", "enum"),
        (lambda p: p.pop("technical"), "technical", "required"),
        (lambda p: p.update({"technical": {"width": 10}}), "technical.duration", "required"),
        (lambda p: p.update({"technical": {"duration": 10, "width": 100}}), "technical.width", "unknown_field"),
        (lambda p: p.update({"technical": {"duration": 0}}), "technical.duration", "range"),
        (lambda p: p.update({"asset_key": "videos/2026/12/abcdef012345.mp3"}), "asset_key", "pattern"),
    ],
)
def test_create_audio_invalid(mutate: Any, field: str, code: str) -> None:
    payload = audio_payload()
    mutate(payload)
    error = _create_error(payload)
    assert _has_error(error, field, code), error.details["errors"]


def test_create_audio_voice_transcript_errors() -> None:
    payload = voice_payload()
    payload.pop("transcript")
    error = _create_error(payload)
    assert _has_error(error, "transcript", "required")
    error = _create_error(voice_payload(transcript=""))
    assert _has_error(error, "transcript", "min_length")


def test_create_audio_duration_precision_checked_by_python() -> None:
    error = _create_error(audio_payload(technical={"duration": 10.123}))
    assert _has_error(error, "technical.duration", "range")


def test_create_with_custom_limits() -> None:
    limits = ValidationLimits(
        caption_min=5,
        caption_max=10,
        description_min=30,
        description_max=60,
        max_tags=1,
        tag_max_len=2,
        max_attributes=1,
    )
    payload = image_payload(
        caption="短标题",
        description="d" * 25,
        tags=["a", "b"],
        extra_keywords=["long"],
        attributes={"x": 1, "y": 2},
    )
    error = _create_error(payload, limits)
    assert _has_error(error, "caption", "min_length")
    assert _has_error(error, "description", "min_length")
    assert _has_error(error, "tags", "max_items")
    assert _has_error(error, "extra_keywords", "max_length")
    assert _has_error(error, "attributes", "max_properties")
    error = _create_error(
        image_payload(caption="a" * 11, description="d" * 61, tags=["a"], attributes={"x": 1}), limits
    )
    assert _has_error(error, "caption", "max_length")
    assert _has_error(error, "description", "max_length")
    error = _create_error(
        image_payload(caption="a" * 5, description="d" * 30, tags=["abc"], attributes={"x": 1}), limits
    )
    assert _has_error(error, "tags", "max_length")


def test_create_python_semantic_checks_with_relaxed_schema(tmp_path: Any) -> None:
    schema_dir = tmp_path / "schema"
    schema_dir.mkdir()
    (schema_dir / "asset_create.json").write_text(
        '{"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object"}',
        encoding="utf-8",
    )
    payload = image_payload(
        transcript="not empty",
        tags=["x" * 41],
        extra_keywords=["y" * 41],
        attributes={"": "v", "z" * 41: "v"},
        batch_id="b" * 65,
    )
    with pytest.raises(CubbyError) as excinfo:
        validate_asset_create(payload, schema_dir=str(schema_dir))
    assert excinfo.value.code == "INVALID_ARGUMENT"
    fields = {(item["field"], item["code"]) for item in excinfo.value.details["errors"]}
    assert ("transcript", "invalid") in fields
    assert ("tags", "max_length") in fields
    assert ("extra_keywords", "max_length") in fields
    assert ("attributes", "required") in fields
    assert ("batch_id", "max_length") in fields


def test_create_long_transcript_with_relaxed_schema(tmp_path: Any) -> None:
    schema_dir = tmp_path / "schema"
    schema_dir.mkdir()
    (schema_dir / "asset_create.json").write_text(
        '{"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object"}',
        encoding="utf-8",
    )
    payload = video_payload(transcript="t" * 20001, technical={"duration": 10, "width": 10, "height": 10})
    with pytest.raises(CubbyError) as excinfo:
        validate_asset_create(payload, schema_dir=str(schema_dir))
    assert _has_error(excinfo.value, "transcript", "max_length")
    payload = audio_payload(category="voice", transcript="")
    with pytest.raises(CubbyError) as excinfo:
        validate_asset_create(payload, schema_dir=str(schema_dir))
    assert _has_error(excinfo.value, "transcript", "required")


def test_patch_normalizes_writable_fields() -> None:
    patch = {
        "category": "  clip ",
        "caption": "  新标题 ",
        "description": f"  {DESCRIPTION}\n\n第二段  ",
        "tags": ["A", "a", " b "],
        "extra_keywords": ["a", "C", "c"],
        "attributes": {" Ｋ ": "v", "n": None},
        "transcript": "   ",
        "batch_id": " b1 ",
        "preview_key": "",
        "proxy_key": PROXY_KEY,
        "if_revision": 2,
    }
    result = validate_asset_patch(patch)
    assert result["category"] == "clip"
    assert result["caption"] == "新标题"
    assert result["description"].endswith("\n\n第二段")
    assert result["tags"] == ["a", "b"]
    assert result["extra_keywords"] == ["c"]
    assert result["attributes"] == {"K": "v", "n": None}
    assert result["transcript"] == ""
    assert result["batch_id"] == "b1"
    assert result["preview_key"] is None
    assert result["proxy_key"] == PROXY_KEY
    assert result["if_revision"] == 2


def test_patch_empty_is_allowed() -> None:
    assert validate_asset_patch({}) == {}


def test_patch_keywords_dedupe_against_existing_tags() -> None:
    result = validate_asset_patch({"extra_keywords": ["Blue", "green"]}, existing_tags=["Blue"])
    assert result["extra_keywords"] == ["green"]
    result = validate_asset_patch(
        {"tags": ["red"], "extra_keywords": ["red", "blue"]},
        existing_tags=["red", "old"],
    )
    assert result["tags"] == ["red"]
    assert result["extra_keywords"] == ["blue"]


@pytest.mark.parametrize("field", IMMUTABLE_FIELDS)
def test_patch_rejects_immutable_fields(field: str) -> None:
    error = _patch_error({field: "x"})
    assert _has_error(error, field, "immutable_field")


def test_patch_rejects_unknown_field() -> None:
    error = _patch_error({"unknown": 1})
    assert _has_error(error, "unknown", "unknown_field")


@pytest.mark.parametrize(
    ("patch", "field", "code"),
    [
        ({"caption": "a"}, "caption", "min_length"),
        ({"description": "short"}, "description", "min_length"),
        ({"tags": []}, "tags", "min_items"),
        ({"extra_keywords": "x"}, "extra_keywords", "type"),
        ({"attributes": {"bad": {"nested": 1}}}, "attributes.bad", "type"),
        ({"preview_key": "bad"}, "preview_key", "pattern"),
        ({"proxy_key": "bad"}, "proxy_key", "pattern"),
        ({"if_revision": 0}, "if_revision", "range"),
        ({"batch_id": "b" * 65}, "batch_id", "max_length"),
        ({"category": "c" * 17}, "category", "max_length"),
    ],
)
def test_patch_schema_errors(patch: dict[str, Any], field: str, code: str) -> None:
    error = _patch_error(patch)
    assert _has_error(error, field, code), error.details["errors"]


def test_create_and_patch_reject_non_finite_attributes() -> None:
    error = _create_error(image_payload(attributes={"score": float("nan")}))
    assert _has_error(error, "attributes.score", "range")
    error = _patch_error({"attributes": {"score": float("inf")}})
    assert _has_error(error, "attributes.score", "range")


def test_patch_python_validation_errors() -> None:
    error = _patch_error({"attributes": {"  ": "v"}})
    assert _has_error(error, "attributes", "required")
    limits = ValidationLimits(
        caption_min=5,
        caption_max=10,
        description_min=30,
        description_max=60,
        max_tags=1,
        tag_max_len=2,
        max_attributes=1,
    )
    error = _patch_error(
        {"caption": "短标题", "description": "d" * 25, "tags": ["a", "b"], "attributes": {"x": 1, "y": 2}},
        limits,
    )
    assert _has_error(error, "caption", "min_length")
    assert _has_error(error, "description", "min_length")
    assert _has_error(error, "tags", "max_items")
    assert _has_error(error, "attributes", "max_properties")
    error = _patch_error({"caption": "a" * 11, "description": "d" * 61, "tags": ["abc"]}, limits)
    assert _has_error(error, "caption", "max_length")
    assert _has_error(error, "description", "max_length")
    assert _has_error(error, "tags", "max_length")
    error = _patch_error({"extra_keywords": ["long"]}, limits)
    assert _has_error(error, "extra_keywords", "max_length")


def test_patch_python_tail_checks_with_relaxed_schema(tmp_path: Any) -> None:
    schema_dir = tmp_path / "schema"
    schema_dir.mkdir()
    (schema_dir / "asset_update.json").write_text(
        '{"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object"}',
        encoding="utf-8",
    )
    with pytest.raises(CubbyError) as excinfo:
        validate_asset_patch(
            {"transcript": "t" * 20001, "batch_id": "b" * 65, "attributes": {"x": 1, "y": 2}},
            ValidationLimits(max_attributes=1),
            schema_dir=str(schema_dir),
        )
    error = excinfo.value
    assert _has_error(error, "transcript", "max_length")
    assert _has_error(error, "batch_id", "max_length")
    assert _has_error(error, "attributes", "max_properties")
