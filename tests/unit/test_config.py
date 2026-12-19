from __future__ import annotations

import json
from pathlib import Path

import pytest

from cubby_library.config import (
    DEFAULT_CONFIG_DATA,
    config_path,
    default_config_data,
    load_config,
)
from cubby_library.errors import CubbyError
from cubby_library.validation.limits import ValidationLimits


def _write_config(home: Path, data: object) -> None:
    path = config_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _expect_config_error(home: Path, env: dict[str, str] | None = None) -> CubbyError:
    with pytest.raises(CubbyError) as excinfo:
        load_config(home, env={} if env is None else env)
    assert excinfo.value.code == "CONFIG_ERROR"
    return excinfo.value


def test_load_config_defaults(tmp_path: Path) -> None:
    config = load_config(tmp_path, env={})
    assert config.server.host == "127.0.0.1"
    assert config.server.port == 8765
    assert config.server.file_port == 8766
    assert config.server.open_browser is True
    assert config.server.public_host is None
    assert config.storage.max_upload_mb == 2048
    assert config.storage.max_json_body_kb == 1024
    assert config.vector.mode == "on"
    assert config.vector.text_model == "bge-small-zh-v1.5"
    assert config.vector.image_model == "chinese-clip-vit-b16"
    assert config.validation == ValidationLimits()
    assert config.retention.usage_days == 90
    assert config.retention.audit_days == 365


def test_default_config_data_is_isolated_copy() -> None:
    copied = default_config_data()
    copied["server"]["port"] = 1
    assert DEFAULT_CONFIG_DATA["server"]["port"] == 8765
    assert "environment" not in default_config_data()
    dev = default_config_data("dev")
    assert dev["server"]["port"] == 8865 and dev["server"]["file_port"] == 8866
    assert config_path(Path("home")) == Path("home") / "config" / "cubby.json"
    with pytest.raises(CubbyError) as exc:
        default_config_data("staging")
    assert exc.value.code == "CONFIG_ERROR"


def test_load_config_file_merge(tmp_path: Path) -> None:
    _write_config(
        tmp_path,
        {
            "server": {"port": 9100, "public_host": "192.168.1.5"},
            "vector": {"mode": "off", "text_model": "custom-text"},
            "validation": {"caption_min": 3},
            "storage": {"max_upload_mb": 100},
            "retention": {"usage_days": 30},
        },
    )
    config = load_config(tmp_path, env={})
    assert config.server.port == 9100
    assert config.server.file_port == 8766
    assert config.server.host == "127.0.0.1"
    assert config.server.public_host == "192.168.1.5"
    assert config.vector.mode == "off"
    assert config.vector.text_model == "custom-text"
    assert config.vector.image_model == "chinese-clip-vit-b16"
    assert config.validation.caption_min == 3
    assert config.validation.caption_max == 120
    assert config.storage.max_upload_mb == 100
    assert config.storage.max_json_body_kb == 1024
    assert config.retention.usage_days == 30
    assert config.retention.audit_days == 365


def test_load_config_unknown_keys(tmp_path: Path) -> None:
    _write_config(tmp_path, {"unknown": {}, "server": {"port": 8765, "nope": 1}})
    error = _expect_config_error(tmp_path)
    fields = {item["field"]: item["code"] for item in error.details["errors"]}
    assert fields == {"unknown": "unknown_key", "server.nope": "unknown_key"}


def test_load_config_file_not_object(tmp_path: Path) -> None:
    _write_config(tmp_path, [])
    error = _expect_config_error(tmp_path)
    assert error.details["errors"][0]["field"] == "$"
    assert error.details["errors"][0]["code"] == "type"


def test_load_config_section_not_object(tmp_path: Path) -> None:
    _write_config(tmp_path, {"server": []})
    error = _expect_config_error(tmp_path)
    assert error.details["errors"][0]["field"] == "server"
    assert error.details["errors"][0]["code"] == "type"


def test_load_config_invalid_json(tmp_path: Path) -> None:
    path = config_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{invalid json", encoding="utf-8")
    error = _expect_config_error(tmp_path)
    assert error.details["errors"][0]["field"] == "$"
    assert error.details["errors"][0]["code"] == "invalid"


def test_load_config_read_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_config(tmp_path, {})
    original = Path.read_text

    def fail_read(self: Path, *args: object, **kwargs: object) -> str:
        if self == config_path(tmp_path):
            raise OSError("denied")
        return original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", fail_read)
    error = _expect_config_error(tmp_path)
    assert error.details["errors"][0]["code"] == "invalid"


@pytest.mark.parametrize(
    ("data", "field", "code"),
    [
        ({"server": {"port": "9000"}}, "server.port", "type"),
        ({"server": {"port": 0}}, "server.port", "range"),
        ({"server": {"port": 65536}}, "server.port", "range"),
        ({"server": {"file_port": 70000}}, "server.file_port", "range"),
        ({"server": {"open_browser": "yes"}}, "server.open_browser", "type"),
        ({"server": {"host": ""}}, "server.host", "min_length"),
        ({"server": {"public_host": ""}}, "server.public_host", "min_length"),
        ({"storage": {"max_upload_mb": 0}}, "storage.max_upload_mb", "range"),
        ({"storage": {"max_json_body_kb": 0}}, "storage.max_json_body_kb", "range"),
        ({"vector": {"mode": "auto"}}, "vector.mode", "enum"),
        ({"validation": {"caption_min": 0}}, "validation.caption_min", "range"),
        ({"validation": {"caption_min": 130}}, "validation.caption_min", "range"),
        ({"validation": {"caption_max": 200}}, "validation.caption_max", "range"),
        ({"validation": {"description_min": 5000}}, "validation.description_min", "range"),
        ({"validation": {"description_max": 5000}}, "validation.description_max", "range"),
        ({"validation": {"max_tags": 0}}, "validation.max_tags", "range"),
        ({"validation": {"max_tags": 21}}, "validation.max_tags", "range"),
        ({"validation": {"tag_max_len": 41}}, "validation.tag_max_len", "range"),
        ({"validation": {"max_attributes": 21}}, "validation.max_attributes", "range"),
        ({"retention": {"usage_days": 0}}, "retention.usage_days", "range"),
    ],
)
def test_load_config_schema_errors(tmp_path: Path, data: dict[str, object], field: str, code: str) -> None:
    _write_config(tmp_path, data)
    error = _expect_config_error(tmp_path)
    errors = error.details["errors"]
    assert any(item["field"] == field and item["code"] == code for item in errors)


@pytest.mark.parametrize(
    "public_host",
    [
        "192.168.1.5",
        "cubby.example:8765",
        "https://cubby.example.com",
        "https://cubby.example.com:443/",
        "[::1]:9000",
        "::1",
        "cubby.example/base",
    ],
)
def test_load_config_valid_public_host(tmp_path: Path, public_host: str) -> None:
    _write_config(tmp_path, {"server": {"public_host": public_host}})
    assert load_config(tmp_path, env={}).server.public_host == public_host


@pytest.mark.parametrize(
    "public_host",
    [
        "http://[bad",
        "https://",
        "http://bad host",
        "http://user:pw@host",
        "cubby.example:",
        "cubby.example:0",
        "cubby.example:70000",
        "ftp://cubby.example",
        "http://cubby.example?x=1",
        "https://例子.测试",
    ],
)
def test_load_config_invalid_public_host(tmp_path: Path, public_host: str) -> None:
    _write_config(tmp_path, {"server": {"public_host": public_host}})
    error = _expect_config_error(tmp_path)
    assert error.details["errors"][0]["field"] == "server.public_host"
    assert error.details["errors"][0]["code"] == "invalid"


@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"server": {"port": 9000, "file_port": 9000}}, "server.file_port"),
        ({"validation": {"caption_min": 50, "caption_max": 10}}, "validation.caption_min"),
        ({"validation": {"description_min": 100, "description_max": 50}}, "validation.description_min"),
    ],
)
def test_load_config_semantic_errors(tmp_path: Path, data: dict[str, object], field: str) -> None:
    _write_config(tmp_path, data)
    error = _expect_config_error(tmp_path)
    assert error.details["errors"][0]["field"] == field
    assert error.details["errors"][0]["code"] == "invalid"


def test_load_config_env_overrides(tmp_path: Path) -> None:
    _write_config(tmp_path, {"server": {"port": 9000, "open_browser": False}})
    env = {
        "CUBBY_HOST": " 0.0.0.0 ",
        "CUBBY_PORT": "9100",
        "CUBBY_FILE_PORT": "9101",
        "CUBBY_VECTOR_MODE": " OFF ",
        "CUBBY_OPEN_BROWSER": "1",
        "CUBBY_OTHER": "ignored",
    }
    config = load_config(tmp_path, env=env)
    assert config.server.host == "0.0.0.0"
    assert config.server.port == 9100
    assert config.server.file_port == 9101
    assert config.vector.mode == "off"
    assert config.server.open_browser is True


def test_load_config_env_blank_values_are_ignored(tmp_path: Path) -> None:
    env = {
        "CUBBY_HOST": "  ",
        "CUBBY_PORT": "",
        "CUBBY_FILE_PORT": " ",
        "CUBBY_VECTOR_MODE": "",
        "CUBBY_OPEN_BROWSER": "",
    }
    config = load_config(tmp_path, env=env)
    assert config.server.host == "127.0.0.1"
    assert config.server.port == 8765
    assert config.server.file_port == 8766
    assert config.vector.mode == "on"
    assert config.server.open_browser is True


def test_load_config_env_zero_open_browser(tmp_path: Path) -> None:
    config = load_config(tmp_path, env={"CUBBY_OPEN_BROWSER": "0"})
    assert config.server.open_browser is False


@pytest.mark.parametrize(
    ("env", "field", "code"),
    [
        ({"CUBBY_PORT": "abc"}, "CUBBY_PORT", "type"),
        ({"CUBBY_FILE_PORT": "abc"}, "CUBBY_FILE_PORT", "type"),
        ({"CUBBY_PORT": "9_100"}, "CUBBY_PORT", "type"),
        ({"CUBBY_FILE_PORT": "9_101"}, "CUBBY_FILE_PORT", "type"),
        ({"CUBBY_OPEN_BROWSER": "yes"}, "CUBBY_OPEN_BROWSER", "enum"),
        ({"CUBBY_VECTOR_MODE": "auto"}, "vector.mode", "enum"),
        ({"CUBBY_PORT": "70000"}, "server.port", "range"),
    ],
)
def test_load_config_env_invalid(tmp_path: Path, env: dict[str, str], field: str, code: str) -> None:
    error = _expect_config_error(tmp_path, env=env)
    errors = error.details["errors"]
    assert any(item["field"] == field and item["code"] == code for item in errors)


def test_load_config_env_semantic_conflict(tmp_path: Path) -> None:
    error = _expect_config_error(tmp_path, env={"CUBBY_PORT": "9100", "CUBBY_FILE_PORT": "9100"})
    assert error.details["errors"][0]["field"] == "server.file_port"


def test_load_config_dev_environment_defaults_and_overrides(tmp_path: Path) -> None:
    dev = load_config(tmp_path, env={"CUBBY_ENV": "dev"})
    assert dev.server.port == 8865 and dev.server.file_port == 8866
    prod = load_config(tmp_path, env={"CUBBY_ENV": " PROD "})
    assert prod.server.port == 8765 and prod.server.file_port == 8766

    _write_config(tmp_path, {"server": {"port": 9200}})
    file_override = load_config(tmp_path, env={"CUBBY_ENV": "dev"})
    assert file_override.server.port == 9200 and file_override.server.file_port == 8866
    env_override = load_config(tmp_path, env={"CUBBY_ENV": "dev", "CUBBY_FILE_PORT": "9201"})
    assert env_override.server.port == 9200 and env_override.server.file_port == 9201


def test_load_config_rejects_invalid_environment(tmp_path: Path) -> None:
    error = _expect_config_error(tmp_path, env={"CUBBY_ENV": "staging"})
    assert "CUBBY_ENV" in error.message
    assert error.hint is not None and "prod" in error.hint and "dev" in error.hint


def test_load_config_reads_process_env_when_env_is_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "CUBBY_ENV",
        "CUBBY_HOST",
        "CUBBY_PORT",
        "CUBBY_FILE_PORT",
        "CUBBY_VECTOR_MODE",
        "CUBBY_OPEN_BROWSER",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CUBBY_PORT", "9999")
    config = load_config(tmp_path)
    assert config.server.port == 9999

    explicit = load_config(tmp_path, env={})
    assert explicit.server.port == 8765

    monkeypatch.setenv("CUBBY_ENV", "dev")
    monkeypatch.delenv("CUBBY_PORT", raising=False)
    assert load_config(tmp_path).server.port == 8865
