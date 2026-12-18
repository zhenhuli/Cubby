from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.validation.schemas import (
    SCHEMA_NAMES,
    default_schema_dir,
    load_schema,
    validate_schema,
)

DRAFT = "https://json-schema.org/draft/2020-12/schema"


def _field_errors(payload: object, name: str = "asset_create.json", **kwargs: Any) -> list[dict[str, str]]:
    with pytest.raises(CubbyError) as excinfo:
        validate_schema(name, payload, **kwargs)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    assert excinfo.value.details["guide"] == "ingest"
    errors = excinfo.value.details["errors"]
    assert isinstance(errors, list)
    return errors


def test_schema_names_and_default_schema_dir() -> None:
    folder = default_schema_dir()
    assert folder.is_dir()
    for name in SCHEMA_NAMES:
        assert (folder / name).is_file()
    assert load_schema("asset.json") is load_schema("asset.json")


def test_contracts_root_prefers_bundled_package_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cubby_library.resources as resources

    package_dir = tmp_path / "pkg"
    bundled = package_dir / "contracts" / "schema"
    bundled.mkdir(parents=True)
    monkeypatch.setattr(resources, "__file__", str(package_dir / "resources.py"))
    assert resources.contracts_root() == package_dir / "contracts"
    source_dir = tmp_path / "src" / "cubby_library"
    source_dir.mkdir(parents=True)
    monkeypatch.setattr(resources, "__file__", str(source_dir / "resources.py"))
    assert resources.contracts_root() == tmp_path / "src" / "contracts"


def test_load_schema_missing(tmp_path: Path) -> None:
    with pytest.raises(CubbyError) as excinfo:
        load_schema("missing.json", schema_dir=str(tmp_path))
    assert excinfo.value.code == "CONFIG_ERROR"
    assert "missing.json" in excinfo.value.message


def test_load_schema_read_and_format_errors(tmp_path: Path) -> None:
    (tmp_path / "broken.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        load_schema("broken.json", schema_dir=str(tmp_path))
    assert excinfo.value.code == "CONFIG_ERROR"

    (tmp_path / "list.json").write_text("[]", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        load_schema("list.json", schema_dir=str(tmp_path))
    assert excinfo.value.code == "CONFIG_ERROR"

    invalid_schema = {"$schema": DRAFT, "type": "not-a-real-type"}
    (tmp_path / "invalid.json").write_text(json.dumps(invalid_schema), encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        load_schema("invalid.json", schema_dir=str(tmp_path))
    assert excinfo.value.code == "CONFIG_ERROR"
    assert "invalid.json" in excinfo.value.message


def test_load_schema_read_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "good.json").write_text(json.dumps({"$schema": DRAFT, "type": "object"}), encoding="utf-8")

    def fail_read(self: Path, *args: object, **kwargs: object) -> str:
        raise OSError("denied")

    monkeypatch.setattr(Path, "read_text", fail_read)
    with pytest.raises(CubbyError) as excinfo:
        load_schema("good.json", schema_dir=str(tmp_path))
    assert excinfo.value.code == "CONFIG_ERROR"


def test_validate_schema_success_and_registry_skips_unreadable(tmp_path: Path) -> None:
    good = {"$schema": DRAFT, "type": "object", "required": ["a", "b"], "properties": {"a": {}, "b": {}}}
    (tmp_path / "custom.json").write_text(json.dumps(good), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{bad", encoding="utf-8")
    (tmp_path / "list.json").write_text("[]", encoding="utf-8")
    validate_schema("custom.json", {"a": 1, "b": 2}, schema_dir=str(tmp_path))
    errors = _field_errors({"a": 1}, "custom.json", schema_dir=str(tmp_path))
    assert errors == [
        {
            "field": "b",
            "code": "required",
            "message": "缺少必填字段：b",
            "hint": "补充该字段后重试",
        }
    ]


def test_validate_schema_additional_properties_without_properties(tmp_path: Path) -> None:
    schema = {"$schema": DRAFT, "type": "object", "additionalProperties": False}
    (tmp_path / "closed.json").write_text(json.dumps(schema), encoding="utf-8")
    errors = _field_errors({"x": 1}, "closed.json", schema_dir=str(tmp_path))
    assert errors[0]["field"] == "x"
    assert errors[0]["code"] == "unknown_field"


def test_validate_schema_error_mappings() -> None:
    errors = _field_errors({"media_type": "image"})
    fields = {(item["field"], item["code"]) for item in errors}
    assert ("asset_key", "required") in fields
    assert ("caption", "required") in fields
    assert ("description", "required") in fields
    assert ("tags", "required") in fields

    payload = {
        "asset_key": "images/2026/12/abcdef012345.png",
        "media_type": "image",
        "caption": "窗台上的橘猫",
        "description": "一只橘猫坐在窗台上，阳光从左侧照进来，背景虚化，画面温暖安静。",
        "tags": ["猫"],
        "technical": {"width": 100},
    }
    errors = _field_errors(payload)
    assert any(item["field"] == "technical" and item["code"] == "invalid" for item in errors)

    video = {
        "asset_key": "videos/2026/12/abcdef012345.mp4",
        "media_type": "video",
        "caption": "海边日落延时",
        "description": "一只橘猫坐在窗台上，阳光从左侧照进来，背景虚化，画面温暖安静。",
        "tags": ["日落"],
        "technical": {"duration": 12.5, "width": 1920, "height": 1080, "fps": 30},
        "preview_key": "previews/2026/12/abcdef012345.jpg",
    }
    errors = _field_errors(video)
    assert any(item["field"] == "technical.fps" and item["code"] == "unknown_field" for item in errors)

    missing_width = dict(video)
    missing_width["technical"] = {"duration": 12.5, "height": 1080}
    errors = _field_errors(missing_width)
    assert any(item["field"] == "technical.width" and item["code"] == "required" for item in errors)

    payload["media_type"] = "text"
    errors = _field_errors(payload)
    assert any(item["field"] == "media_type" and item["code"] == "enum" for item in errors)
