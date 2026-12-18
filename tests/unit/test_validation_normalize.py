from __future__ import annotations

from cubby_library.validation.limits import ValidationLimits
from cubby_library.validation.normalize import (
    dedupe_preserve,
    normalize_attributes,
    normalize_keywords,
    normalize_tag,
    normalize_tags,
    normalize_text,
    sanitize_source_filename,
)


def test_validation_limits_defaults() -> None:
    limits = ValidationLimits()
    assert limits.caption_min == 2
    assert limits.caption_max == 120
    assert limits.description_min == 20
    assert limits.description_max == 4000
    assert limits.max_tags == 20
    assert limits.tag_max_len == 40
    assert limits.max_attributes == 20


def test_normalize_text_single_line_nfkc_and_whitespace() -> None:
    assert normalize_text("  ＡＢＣ\t　１２３  ") == "ABC 123"
    assert normalize_text("a\t\t b\nc") == "a b c"
    assert normalize_text("   ") == ""


def test_normalize_text_multiline_preserves_newlines() -> None:
    raw = "  第一行\t内容 \r\n\r\n 第二行   尾巴  \r 第三行  "
    assert normalize_text(raw, multiline=True) == "第一行 内容\n\n第二行 尾巴\n第三行"
    assert normalize_text("\n\n  \n", multiline=True) == ""


def test_normalize_tag_lowercases_and_normalizes() -> None:
    assert normalize_tag("  Ｒａｂｂｉｔ  故事 ") == "rabbit 故事"
    assert normalize_tag(" ") == ""


def test_dedupe_preserve_removes_empty_and_duplicates_in_order() -> None:
    assert dedupe_preserve(["b", "", "a", "b", "c", "a"]) == ["b", "a", "c"]
    assert dedupe_preserve([]) == []


def test_normalize_tags_and_keywords() -> None:
    assert normalize_tags([" 猫 ", "Dog", "dog", "", "猫"]) == ["猫", "dog"]
    assert normalize_keywords(["Foo", " foo ", "bar", "BAR", "baz"], ["foo", "tag"]) == ["bar", "baz"]


def test_normalize_attributes_accepts_flat_scalars() -> None:
    normalized, errors = normalize_attributes(
        {
            " 颜色 ": "红",
            "时长": 12,
            "比例": 1.5,
            "有声音": True,
            "为空": None,
            "空字符串": "",
        }
    )
    assert errors == []
    assert normalized == {
        "颜色": "红",
        "时长": 12,
        "比例": 1.5,
        "有声音": True,
        "为空": None,
        "空字符串": "",
    }


def test_normalize_attributes_later_key_overrides() -> None:
    normalized, errors = normalize_attributes({"Ｎame": "first", " Name ": "second"})
    assert errors == []
    assert normalized == {"Name": "second"}


def test_normalize_attributes_errors() -> None:
    long_key = "x" * 41
    normalized, errors = normalize_attributes(
        {
            "  ": "empty-key",
            long_key: "too-long",
            "nested": {"a": 1},
            "list": [1, 2],
            "bad": object(),
            "ok": "value",
        }
    )
    assert normalized == {"ok": "value"}
    assert [(item["field"], item["code"]) for item in errors] == [
        ("attributes", "required"),
        (f"attributes.{long_key}", "max_length"),
        ("attributes.nested", "type"),
        ("attributes.list", "type"),
        ("attributes.bad", "type"),
    ]


def test_normalize_attributes_rejects_non_finite_numbers() -> None:
    normalized, errors = normalize_attributes(
        {"nan": float("nan"), "inf": float("inf"), "负无穷": float("-inf"), "ok": 1.5}
    )
    assert normalized == {"ok": 1.5}
    assert [(item["field"], item["code"]) for item in errors] == [
        ("attributes.nan", "range"),
        ("attributes.inf", "range"),
        ("attributes.负无穷", "range"),
    ]


def test_sanitize_source_filename_strips_paths_and_controls() -> None:
    assert sanitize_source_filename("/tmp/素材/  视频\x00名  称.mp4 ") == "视频名 称.mp4"
    assert sanitize_source_filename("C:\\Users\\demo\\clip.mp4") == "clip.mp4"
    assert sanitize_source_filename("../../etc/passwd") == "passwd"
    assert sanitize_source_filename(" \x01 ") == "file"
    assert sanitize_source_filename("") == "file"


def test_sanitize_source_filename_truncates_to_120_chars() -> None:
    name = "a" * 200 + ".mp4"
    result = sanitize_source_filename(name)
    assert len(result) == 120
    assert result == "a" * 120
