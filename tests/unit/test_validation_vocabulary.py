from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.validation.vocabulary import (
    DEFAULT_VOCABULARY,
    default_vocabulary,
    load_vocabulary,
    validate_vocabulary_data,
    vocabulary_path,
)


def _vocab(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "version": 1,
        "groups": [{"name": "主体", "tags": ["人物", "动物"]}],
        "aliases": {"白兔": "兔子"},
        "forbidden": ["敏感词"],
    }
    data.update(overrides)
    return data


def _expect_vocab_error(data: object) -> CubbyError:
    with pytest.raises(CubbyError) as excinfo:
        validate_vocabulary_data(data)
    assert excinfo.value.code == "CONFIG_ERROR"
    return excinfo.value


def _has_error(error: CubbyError, field: str, code: str) -> bool:
    errors = error.details.get("errors", [])
    return any(isinstance(item, dict) and item.get("field") == field and item.get("code") == code for item in errors)


def test_default_vocabulary_is_empty_and_isolated() -> None:
    first = default_vocabulary()
    assert first == {"version": 1, "groups": [], "aliases": {}, "forbidden": []}
    first["groups"].append({"name": "x", "tags": []})
    assert DEFAULT_VOCABULARY["groups"] == []
    assert vocabulary_path(Path("home")) == Path("home") / "config" / "vocabulary.json"


def test_validate_vocabulary_normalizes() -> None:
    result = validate_vocabulary_data(
        {
            "version": 3,
            "groups": [
                {"name": "  主体 ", "tags": [" 人物 ", "ＡＢＣ", "abc"]},
                {"name": "场景", "tags": [" 室内 "]},
            ],
            "aliases": {" 白兔 ": " 兔子 ", "Ｒａｂｂｉｔ": " 兔 "},
            "forbidden": [" 敏感词 ", "bad", "BAD"],
        }
    )
    assert result == {
        "version": 3,
        "groups": [{"name": "主体", "tags": ["人物", "abc"]}, {"name": "场景", "tags": ["室内"]}],
        "aliases": {"白兔": "兔子", "rabbit": "兔"},
        "forbidden": ["敏感词", "bad"],
    }


def test_validate_vocabulary_schema_errors_wrapped_as_config_error() -> None:
    error = _expect_vocab_error({"version": 0, "groups": "bad", "aliases": {}, "forbidden": []})
    assert error.details["errors"]
    error = _expect_vocab_error([])
    assert error.message == "词表字段校验失败"


@pytest.mark.parametrize(
    ("data", "field", "code"),
    [
        (
            {"version": 1, "groups": [{"name": " ", "tags": []}], "aliases": {}, "forbidden": []},
            "groups.name",
            "required",
        ),
        (
            {
                "version": 1,
                "groups": [{"name": "A", "tags": ["兔"]}, {"name": "B", "tags": ["兔"]}],
                "aliases": {},
                "forbidden": [],
            },
            "groups.tags",
            "duplicate",
        ),
        (
            {"version": 1, "groups": [], "aliases": {" ": "兔子"}, "forbidden": []},
            "aliases",
            "required",
        ),
        (
            {"version": 1, "groups": [], "aliases": {"白兔": "  "}, "forbidden": []},
            "aliases",
            "required",
        ),
        (
            {"version": 1, "groups": [], "aliases": {"Rabbit": "兔子", " rabbit ": "兔"}, "forbidden": []},
            "aliases",
            "duplicate",
        ),
        (
            {"version": 1, "groups": [], "aliases": {"a": "b", "b": "c"}, "forbidden": []},
            "aliases",
            "invalid",
        ),
    ],
)
def test_validate_vocabulary_semantic_errors(data: dict[str, Any], field: str, code: str) -> None:
    error = _expect_vocab_error(data)
    assert _has_error(error, field, code), error.details["errors"]


def test_aliases_chain_error_detected() -> None:
    error = _expect_vocab_error(_vocab(aliases={"别名": "规范", "规范": "目标"}))
    assert _has_error(error, "aliases", "invalid")


def test_load_vocabulary_missing_returns_default(tmp_path: Path) -> None:
    assert load_vocabulary(tmp_path) == default_vocabulary()


def test_load_vocabulary_valid_file(tmp_path: Path) -> None:
    path = vocabulary_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_vocab(version=2), ensure_ascii=False), encoding="utf-8")
    result = load_vocabulary(tmp_path)
    assert result["version"] == 2
    assert result["groups"] == [{"name": "主体", "tags": ["人物", "动物"]}]
    assert result["aliases"] == {"白兔": "兔子"}
    assert result["forbidden"] == ["敏感词"]


def test_load_vocabulary_invalid_json(tmp_path: Path) -> None:
    path = vocabulary_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{bad json", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        load_vocabulary(tmp_path)
    assert excinfo.value.code == "CONFIG_ERROR"


def test_load_vocabulary_read_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = vocabulary_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")

    def fail_read(self: Path, *args: object, **kwargs: object) -> str:
        raise OSError("denied")

    monkeypatch.setattr(Path, "read_text", fail_read)
    with pytest.raises(CubbyError) as excinfo:
        load_vocabulary(tmp_path)
    assert excinfo.value.code == "CONFIG_ERROR"


def test_load_vocabulary_invalid_content(tmp_path: Path) -> None:
    path = vocabulary_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 0}), encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        load_vocabulary(tmp_path)
    assert excinfo.value.code == "CONFIG_ERROR"
