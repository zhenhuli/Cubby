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


def test_token_mcp_config_uses_lan_address_for_normal_tokens(tmp_path: Path) -> None:
    home = make_home(tmp_path, {"server": {"host": "0.0.0.0", "port": 8765, "file_port": 8766}})
    context = build_context(home)
    controller = ServerModeController(
        home=home,
        host="0.0.0.0",
        port=8765,
        file_port=8766,
        lan_addresses_provider=lambda: ["192.168.1.20"],
        switch_delay=0.0,
    )
    app = create_app(context=context, mode_controller=controller)
    host = TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        client=("127.0.0.1", 50000),
        headers=host_headers(context),
    )
    try:
        created = host.post("/api/tokens", json={"name": "设计同事", "permission": "read"}).json()
        cfg = host.get(f"/api/tokens/{created['token_id']}/mcp-config")
        assert cfg.status_code == 200
        assert cfg.headers["cache-control"] == "no-store"
        body = cfg.json()
        assert body["url"] == "http://192.168.1.20:8765/mcp"
        assert body["is_local"] is False
        block = body["config"]["mcpServers"]["cubby"]
        assert block["type"] == "http" and block["url"] == body["url"]
        assert block["headers"] == {"Authorization": f"Bearer {created['secret']}"}
        assert json.loads(body["text"]) == body["config"]
        host_token = next(item for item in host.get("/api/tokens").json()["items"] if item["is_host"])
        host_cfg = host.get(f"/api/tokens/{host_token['token_id']}/mcp-config").json()
        assert host_cfg["url"] == "http://127.0.0.1:8765/mcp"
        assert host_cfg["is_local"] is True
    finally:
        host.close()
        context.close()


def test_token_mcp_config_prefers_public_url_and_needs_lan_address(tmp_path: Path) -> None:
    public_home = make_home(
        tmp_path / "public", {"server": {"host": "0.0.0.0", "public_host": "https://cubby.example.com"}}
    )
    public_context = build_context(public_home)
    public_controller = ServerModeController(
        home=public_home,
        host="0.0.0.0",
        port=8765,
        file_port=8766,
        public_host="https://cubby.example.com",
        lan_addresses_provider=lambda: ["192.168.1.20"],
    )
    public_app = create_app(context=public_context, mode_controller=public_controller)
    public_host = TestClient(
        public_app,
        base_url="http://127.0.0.1:8765",
        client=("127.0.0.1", 50000),
        headers=host_headers(public_context),
    )
    try:
        created = public_host.post("/api/tokens", json={"name": "远程同事", "permission": "read"}).json()
        body = public_host.get(f"/api/tokens/{created['token_id']}/mcp-config").json()
        assert body["url"] == "https://cubby.example.com/mcp"
        assert body["is_local"] is False
    finally:
        public_host.close()
        public_context.close()

    bare_home = make_home(tmp_path / "bare", {"server": {"host": "0.0.0.0", "port": 8765}})
    bare_context = build_context(bare_home)
    bare_controller = ServerModeController(
        home=bare_home,
        host="0.0.0.0",
        port=8765,
        file_port=8766,
        lan_addresses_provider=lambda: [],
    )
    bare_app = create_app(context=bare_context, mode_controller=bare_controller)
    loopback = TestClient(
        bare_app,
        base_url="http://127.0.0.1:8765",
        client=("127.0.0.1", 50000),
        headers=host_headers(bare_context),
    )
    via_lan = TestClient(
        bare_app,
        base_url="http://192.168.1.30:8765",
        client=("127.0.0.1", 50000),
        headers=host_headers(bare_context),
    )
    try:
        created = loopback.post("/api/tokens", json={"name": "无地址同事", "permission": "read"}).json()
        blocked = loopback.get(f"/api/tokens/{created['token_id']}/mcp-config")
        assert blocked.status_code == 503
        assert blocked.json()["error"]["code"] == "RUNTIME_UNAVAILABLE"
        fallback = via_lan.get(f"/api/tokens/{created['token_id']}/mcp-config")
        assert fallback.status_code == 200
        assert fallback.json()["url"] == "http://192.168.1.30:8765/mcp"
    finally:
        loopback.close()
        via_lan.close()
        bare_context.close()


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
