"""主机专属服务控制端点（状态/模式/停止）的接口测试。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from cubby_library.interfaces.context import AppContext, build_context
from cubby_library.interfaces.rest.app import create_app
from cubby_library.interfaces.server_control import ServerControl
from tests.helpers import auth_headers, create_token, make_home


@contextmanager
def _app(
    tmp_path: Path, mode: str = "local", control: ServerControl | None = None
) -> Iterator[tuple[Path, AppContext, TestClient, TestClient]]:
    host = "127.0.0.1" if mode == "local" else "0.0.0.0"
    home = make_home(tmp_path, {"server": {"host": host}})
    ctx = build_context(home, start_worker=False)
    app = create_app(context=ctx, control=control)
    host_client = TestClient(app, client=("127.0.0.1", 50000))
    lan_client = TestClient(app, client=("192.168.1.50", 51000))
    try:
        yield home, ctx, host_client, lan_client
    finally:
        host_client.close()
        lan_client.close()
        ctx.close()


def test_server_status_is_host_only(tmp_path: Path) -> None:
    with _app(tmp_path) as (_home, _ctx, host_client, lan_client):
        response = host_client.get("/api/server/status")
        assert response.status_code == 200
        payload = response.json()
        assert payload["mode"] == "local"
        assert payload["host"] == "127.0.0.1"
        assert payload["port"] == 8765
        assert payload["file_port"] == 8766
        assert payload["local_url"] == "http://127.0.0.1:8765/"
        assert payload["mcp_local_url"] == "http://127.0.0.1:8765/mcp"
        assert payload["lan_urls"] == []
        assert "home" not in payload and "pid" not in payload
        token = create_token(host_client, "lan-reader", "read")
        denied = lan_client.get("/api/server/status", headers=auth_headers(token))
        assert denied.status_code == 403
        assert denied.json()["error"]["details"]["reason"] == "host_only"


def test_server_mode_validation_and_host_only(tmp_path: Path) -> None:
    with _app(tmp_path) as (home, _ctx, host_client, lan_client):
        for body in ({}, {"mode": "bad"}, {"mode": 1}):
            response = host_client.post("/api/server/mode", json=body)
            assert response.status_code == 400
            error = response.json()["error"]
            assert error["code"] == "INVALID_ARGUMENT"
            assert error["details"]["errors"][0]["field"] == "mode"
        token = create_token(host_client, "lan-writer", "write")
        denied = lan_client.post("/api/server/mode", json={"mode": "lan"}, headers=auth_headers(token))
        assert denied.status_code == 403
        assert json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8")) == {
            "server": {"open_browser": False, "host": "127.0.0.1"}
        }


def test_server_mode_switch_queues_restart_and_records_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("cubby_library.interfaces.server_control.lan_ipv4_addresses", lambda: ["192.168.1.8"])
    control = ServerControl()
    with _app(tmp_path, control=control) as (home, _ctx, host_client, _lan_client):
        response = host_client.post("/api/server/mode", json={"mode": "lan"})
        assert response.status_code == 200
        payload = response.json()
        assert payload["ok"] is True
        assert payload["mode"] == "lan"
        assert payload["host"] == "0.0.0.0"
        assert payload["changed"] is True
        assert payload["restarting"] is True
        assert payload["lan_urls"] == ["http://192.168.1.8:8765/"]
        command = control.wait(timeout=0.1)
        assert command is not None and command.kind == "restart" and command.mode == "lan"
        raw = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
        assert raw["server"]["host"] == "0.0.0.0"
        logs = host_client.get("/api/audit", params={"action": "server.mode"}).json()
        assert logs["total"] == 1
        item = logs["items"][0]
        assert item["action"] == "server.mode"
        assert item["detail"] == {"mode": "lan", "host": "0.0.0.0"}


def test_server_mode_same_mode_and_without_control(tmp_path: Path) -> None:
    control = ServerControl()
    with _app(tmp_path, control=control) as (_home, _ctx, host_client, _lan_client):
        same = host_client.post("/api/server/mode", json={"mode": "local"})
        assert same.status_code == 200
        assert same.json()["changed"] is False and same.json()["restarting"] is False
        assert control.wait(timeout=0.05) is None
    with _app(tmp_path / "no-control", mode="lan") as (home, _ctx, host_client, _lan_client):
        response = host_client.post("/api/server/mode", json={"mode": "local"})
        assert response.status_code == 200
        payload = response.json()
        assert payload["changed"] is True and payload["restarting"] is False
        raw = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
        assert raw["server"]["host"] == "127.0.0.1"


def test_server_shutdown_requires_control_and_host(tmp_path: Path) -> None:
    with _app(tmp_path) as (_home, _ctx, host_client, lan_client):
        missing = host_client.post("/api/server/shutdown")
        assert missing.status_code == 503
        assert missing.json()["error"]["code"] == "RUNTIME_UNAVAILABLE"
        token = create_token(host_client, "lan-writer", "write")
        denied = lan_client.post("/api/server/shutdown", headers=auth_headers(token))
        assert denied.status_code == 403
    control = ServerControl()
    with _app(tmp_path / "with-control", control=control) as (_home, _ctx, host_client, _lan_client):
        response = host_client.post("/api/server/shutdown", json={})
        assert response.status_code == 200
        assert response.json() == {"ok": True, "stopping": True}
        command = control.wait(timeout=0.1)
        assert command is not None and command.kind == "stop"
