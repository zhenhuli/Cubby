"""ServerControl 命令通道、状态载荷、局域网地址与实例记录/健康探测的单元测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cubby_library.config import config_with_mode, load_config
from cubby_library.interfaces import instance as instance_module
from cubby_library.interfaces import server_control
from cubby_library.interfaces.instance import (
    InstanceRecord,
    clear_instance,
    instance_path,
    probe_health,
    read_instance,
    write_instance,
)
from cubby_library.interfaces.server_control import ServerControl, lan_ipv4_addresses, server_status_payload


class _Response:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def test_server_control_queue_commands() -> None:
    control = ServerControl()
    assert control.wait(timeout=0.01) is None
    control.request_mode("lan")
    control.request_stop()
    first = control.wait(timeout=1.0)
    second = control.wait(timeout=1.0)
    assert first is not None and first.kind == "restart" and first.mode == "lan"
    assert second is not None and second.kind == "stop" and second.mode is None


def test_lan_ipv4_addresses_filters_loopback_and_duplicates(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = ["127.0.0.1", "192.168.1.8", "169.254.1.2", "192.168.1.8", "10.0.0.5"]
    monkeypatch.setattr(server_control.socket, "gethostbyname_ex", lambda host: ("host", [], raw))
    assert lan_ipv4_addresses() == ["192.168.1.8", "10.0.0.5"]


def test_lan_ipv4_addresses_handles_resolution_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(host: str) -> Any:
        raise OSError("dns")

    monkeypatch.setattr(server_control.socket, "gethostbyname_ex", _boom)
    assert lan_ipv4_addresses() == []


def test_server_status_payload_local_and_lan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_config(tmp_path, env={})
    local = server_status_payload(config)
    assert local["mode"] == "local"
    assert local["host"] == "127.0.0.1"
    assert local["lan_urls"] == []
    assert local["local_url"] == "http://127.0.0.1:8765/"
    assert local["mcp_local_url"] == "http://127.0.0.1:8765/mcp"
    monkeypatch.setattr(server_control, "lan_ipv4_addresses", lambda: ["192.168.1.8"])
    lan = server_status_payload(config_with_mode(config, "lan"))
    assert lan["mode"] == "lan"
    assert lan["host"] == "0.0.0.0"
    assert lan["lan_urls"] == ["http://192.168.1.8:8765/"]


def test_instance_write_read_clear_roundtrip(tmp_path: Path) -> None:
    record = InstanceRecord(
        pid=123,
        host="127.0.0.1",
        port=8765,
        file_port=8766,
        mode="local",
        started_at="2026-12-18T10:00:00+08:00",
    )
    write_instance(tmp_path, record)
    assert instance_path(tmp_path) == tmp_path / "data" / "instance.json"
    assert read_instance(tmp_path) == record
    clear_instance(tmp_path, pid=999)
    assert read_instance(tmp_path) == record
    clear_instance(tmp_path, pid=123)
    assert read_instance(tmp_path) is None
    clear_instance(tmp_path)
    clear_instance(tmp_path, pid=123)


def test_read_instance_tolerates_bad_files(tmp_path: Path) -> None:
    path = instance_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("not json", encoding="utf-8")
    assert read_instance(tmp_path) is None
    path.write_text(json.dumps([1]), encoding="utf-8")
    assert read_instance(tmp_path) is None
    path.write_text(json.dumps({"pid": "x"}), encoding="utf-8")
    assert read_instance(tmp_path) is None
    valid = {"pid": 1, "host": "h", "port": 1, "file_port": 2, "mode": "local", "started_at": "t"}
    path.write_text(json.dumps(valid), encoding="utf-8")
    assert read_instance(tmp_path) is not None


def test_probe_health_distinguishes_cubby_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        instance_module.urllib.request, "urlopen", lambda url, timeout: _Response(b'{"service": "cubby"}')
    )
    assert probe_health(8765) is True
    monkeypatch.setattr(
        instance_module.urllib.request, "urlopen", lambda url, timeout: _Response(b'{"service": "other"}')
    )
    assert probe_health(8765) is False

    def _boom(url: str, timeout: float) -> Any:
        raise OSError("refused")

    monkeypatch.setattr(instance_module.urllib.request, "urlopen", _boom)
    assert probe_health(8765) is False
