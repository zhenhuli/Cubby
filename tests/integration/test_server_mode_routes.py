"""运行模式端点集成测试：权限、config.mode、无控制器行为与在线切换成功路径。"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from cubby_library.interfaces.context import build_context
from cubby_library.interfaces.rest.app import create_app
from cubby_library.interfaces.server_runtime import ServerModeController
from tests.helpers import auth_headers, create_token, host_headers, make_home


def _wait_until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("等待条件超时")


def test_server_mode_routes_require_host_and_expose_snapshot(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    context = build_context(home)
    applied: list[str] = []
    controller = ServerModeController(
        home=home,
        host="127.0.0.1",
        port=8765,
        file_port=8766,
        lan_addresses_provider=lambda: ["192.168.1.20"],
        switch_delay=0.0,
    )
    controller.attach(applied.append)
    app = create_app(context=context, mode_controller=controller)
    host = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000), headers=host_headers(context))
    lan = TestClient(app, base_url="http://127.0.0.1", client=("192.168.1.50", 51000))
    try:
        assert host.get("/api/config").json()["mode"] == "local"
        snap = host.get("/api/server/mode")
        assert snap.status_code == 200
        body = snap.json()
        assert body["mode"] == "local" and body["host"] == "127.0.0.1"
        assert body["switchable"] is True
        assert body["lan_urls"] == ["http://192.168.1.20:8765/"]
        assert "secret" not in snap.text

        writer = create_token(host, "局域网同事", "write")
        assert lan.get("/api/server/mode").status_code == 401
        assert lan.get("/api/server/mode", headers=auth_headers(writer)).status_code == 403
        denied = lan.post("/api/server/mode", json={"mode": "lan"}, headers=auth_headers(writer))
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "FORBIDDEN"
        assert lan.get("/api/config").json()["mode"] == "local"
        assert applied == []
    finally:
        host.close()
        lan.close()
        context.close()


def test_server_mode_switch_validates_and_persists(tmp_path: Path) -> None:
    home = make_home(tmp_path, {"server": {"host": "127.0.0.1", "port": 8765, "file_port": 8766}})
    context = build_context(home)
    applied: list[str] = []
    controller = ServerModeController(
        home=home,
        host="127.0.0.1",
        port=8765,
        file_port=8766,
        lan_addresses_provider=lambda: [],
        switch_delay=0.0,
    )
    controller.attach(applied.append)
    app = create_app(context=context, mode_controller=controller)
    host = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000), headers=host_headers(context))
    try:
        invalid = host.post("/api/server/mode", json={"mode": "bridge"})
        assert invalid.status_code == 400
        assert invalid.json()["error"]["code"] == "INVALID_ARGUMENT"
        missing = host.post("/api/server/mode", json={})
        assert missing.status_code == 400
        switched = host.post("/api/server/mode", json={"mode": "lan"})
        assert switched.status_code == 200
        payload = switched.json()
        assert payload["ok"] is True and payload["changed"] is True
        _wait_until(lambda: controller.snapshot()["mode"] == "lan" and controller.snapshot()["pending_mode"] is None)
        assert applied == ["0.0.0.0"]
        assert host.get("/api/config").json()["mode"] == "lan"
        assert host.get("/api/server/mode").json()["mode"] == "lan"
        data = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
        assert data["server"]["host"] == "0.0.0.0"
        assert data["server"]["port"] == 8765
    finally:
        host.close()
        context.close()


def test_server_mode_routes_without_controller(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    context = build_context(home)
    app = create_app(context=context)
    host = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000), headers=host_headers(context))
    try:
        snap = host.get("/api/server/mode")
        assert snap.status_code == 200
        body = snap.json()
        assert body["mode"] == "local" and body["switchable"] is False
        assert body["lan_urls"] == [] and body["public_url"] is None
        denied = host.post("/api/server/mode", json={"mode": "lan"})
        assert denied.status_code == 503
        assert denied.json()["error"]["code"] == "RUNTIME_UNAVAILABLE"
        assert host.get("/api/config").json()["mode"] == "local"
    finally:
        host.close()
        context.close()


@pytest.mark.parametrize("host_value,expected", [("0.0.0.0", "lan"), ("127.0.0.1", "local")])
def test_config_mode_reflects_configured_host_without_controller(
    tmp_path: Path, host_value: str, expected: str
) -> None:
    home = make_home(tmp_path, {"server": {"host": host_value}})
    context = build_context(home)
    app = create_app(context=context)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000), headers=host_headers(context))
    try:
        assert client.get("/api/config").json()["mode"] == expected
        assert client.get("/api/server/mode").json()["mode"] == expected
    finally:
        client.close()
        context.close()


def test_server_mode_switch_returns_snapshot_from_controller(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    context = build_context(home)
    applied: list[str] = []
    controller = ServerModeController(
        home=home,
        host="127.0.0.1",
        port=8765,
        file_port=8766,
        switch_delay=0.2,
    )
    controller.attach(applied.append)
    app = create_app(context=context, mode_controller=controller)
    host = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000), headers=host_headers(context))
    try:
        first = host.post("/api/server/mode", json={"mode": "lan"})
        assert first.status_code == 200
        assert first.json()["pending_mode"] == "lan" and first.json()["mode"] == "local"
        conflict = host.post("/api/server/mode", json={"mode": "local"})
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "CONFLICT"
        _wait_until(lambda: controller.snapshot()["mode"] == "lan" and controller.snapshot()["pending_mode"] is None)
        assert applied == ["0.0.0.0"]
    finally:
        host.close()
        context.close()
