"""配置模式映射与 server.host 写入的单元测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cubby_library.config import (
    config_path,
    config_with_mode,
    host_for_mode,
    load_config,
    mode_for_host,
    set_server_host,
)
from cubby_library.errors import CubbyError


def test_host_mode_mapping_and_invalid_mode() -> None:
    assert host_for_mode("local") == "127.0.0.1"
    assert host_for_mode("lan") == "0.0.0.0"
    assert mode_for_host("0.0.0.0") == "lan"
    assert mode_for_host("::") == "lan"
    assert mode_for_host("127.0.0.1") == "local"
    assert mode_for_host("192.168.1.8") == "local"
    with pytest.raises(CubbyError) as excinfo:
        host_for_mode("bogus")
    assert excinfo.value.code == "INVALID_ARGUMENT"
    assert excinfo.value.details["errors"][0]["field"] == "mode"


def test_config_with_mode_preserves_other_server_fields(tmp_path: Path) -> None:
    config = load_config(tmp_path, env={"CUBBY_PORT": "9100"})
    updated = config_with_mode(config, "lan")
    assert updated.server.host == "0.0.0.0"
    assert updated.server.port == 9100
    assert config.server.host == "127.0.0.1"
    with pytest.raises(CubbyError):
        config_with_mode(config, "invalid")


def test_set_server_host_creates_and_preserves_config(tmp_path: Path) -> None:
    home = tmp_path / "home"
    path = set_server_host(home, "0.0.0.0")
    assert path == config_path(home)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw == {"server": {"host": "0.0.0.0"}}
    assert load_config(home, env={}).server.host == "0.0.0.0"

    path.write_text(json.dumps({"server": {"port": 9000}, "vector": {"mode": "off"}}), encoding="utf-8")
    set_server_host(home, "127.0.0.1")
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw == {"server": {"host": "127.0.0.1", "port": 9000}, "vector": {"mode": "off"}}
    assert load_config(home, env={}).server.port == 9000


def test_set_server_host_rejects_broken_config_without_overwriting(tmp_path: Path) -> None:
    home = tmp_path / "home"
    path = config_path(home)
    path.parent.mkdir(parents=True)
    cases = ["not json", "[]", json.dumps({"server": "bad"}), json.dumps({"unknown": 1})]
    for text in cases:
        path.write_text(text, encoding="utf-8")
        with pytest.raises(CubbyError) as excinfo:
            set_server_host(home, "0.0.0.0")
        assert excinfo.value.code == "CONFIG_ERROR"
        assert path.read_text(encoding="utf-8") == text


def test_set_server_host_wraps_storage_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"

    def _broken_replace(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("cubby_library.config.os.replace", _broken_replace)
    with pytest.raises(CubbyError) as excinfo:
        set_server_host(home, "0.0.0.0")
    assert excinfo.value.code == "STORAGE_ERROR"
