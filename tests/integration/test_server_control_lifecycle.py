"""真实服务进程的启停与模式切换集成测试：serve 前台循环、desktop 会话经 REST 原地重启与优雅停止。"""

from __future__ import annotations

import argparse
import contextlib
import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from cubby_library.interfaces import cli, desktop
from cubby_library.interfaces.instance import read_instance
from tests.helpers import make_home


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _wait_ports_closed(*ports: int, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if all(not _port_open(port) for port in ports):
            return True
        time.sleep(0.1)
    return False


def _health_service(port: int) -> str | None:
    try:
        response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=1.0)
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    payload = response.json()
    return str(payload.get("service")) if isinstance(payload, dict) else None


def _wait_status(port: int, predicate: Any, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        try:
            response = httpx.get(f"http://127.0.0.1:{port}/api/server/status", timeout=1.0)
            if response.status_code == 200:
                last = response.json()
                if predicate(last):
                    return dict(last)
        except httpx.HTTPError:
            pass
        time.sleep(0.15)
    raise AssertionError(f"等待服务状态超时，最后状态：{last}")


def _write_config(home: Path) -> None:
    make_home(home, {"vector": {"mode": "off"}, "server": {"open_browser": False}})


def test_serve_mode_switch_round_trip_and_shutdown(tmp_path: Path) -> None:
    port = _free_port()
    file_port = _free_port()
    home = tmp_path / "home"
    _write_config(home)
    result: dict[str, Any] = {}

    def _serve() -> None:
        args = ["serve", "--home", str(home), "--port", str(port), "--file-port", str(file_port), "--no-browser"]
        result["code"] = cli.main(args)

    worker = threading.Thread(target=_serve, name="cubby-serve-integration", daemon=True)
    worker.start()
    try:
        status = _wait_status(port, lambda item: item.get("port") == port)
        assert status["mode"] == "local" and status["host"] == "127.0.0.1"
        assert _health_service(port) == "cubby" and _health_service(file_port) == "cubby"
        record = read_instance(home)
        assert record is not None and (record.port, record.file_port, record.mode) == (port, file_port, "local")

        same = httpx.post(f"http://127.0.0.1:{port}/api/server/mode", json={"mode": "local"}, timeout=5.0)
        assert same.status_code == 200 and same.json()["changed"] is False
        assert _wait_status(port, lambda item: item["mode"] == "local")["host"] == "127.0.0.1"

        to_lan = httpx.post(f"http://127.0.0.1:{port}/api/server/mode", json={"mode": "lan"}, timeout=5.0)
        assert to_lan.status_code == 200
        assert to_lan.json()["changed"] is True and to_lan.json()["restarting"] is True
        lan = _wait_status(port, lambda item: item["mode"] == "lan" and item["host"] == "0.0.0.0")
        assert lan["port"] == port and lan["file_port"] == file_port
        assert json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))["server"]["host"] == "0.0.0.0"
        assert _health_service(file_port) == "cubby"

        to_local = httpx.post(f"http://127.0.0.1:{port}/api/server/mode", json={"mode": "local"}, timeout=5.0)
        assert to_local.status_code == 200 and to_local.json()["changed"] is True
        local = _wait_status(port, lambda item: item["mode"] == "local" and item["host"] == "127.0.0.1")
        assert local["port"] == port
    finally:
        with contextlib.suppress(httpx.HTTPError):
            httpx.post(f"http://127.0.0.1:{port}/api/server/shutdown", json={}, timeout=5.0)
        worker.join(timeout=20)
    assert result.get("code") == 0
    assert _wait_ports_closed(port, file_port) is True
    assert _health_service(port) is None
    assert read_instance(home) is None


class _WindowProc:
    def __init__(self, released: threading.Event) -> None:
        self.released = released
        self.terminated = False

    def poll(self) -> int | None:
        return 0 if self.released.is_set() else None

    def terminate(self) -> None:
        self.terminated = True
        self.released.set()


def test_desktop_rest_mode_switch_and_shutdown_keeps_window(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    port = _free_port()
    file_port = _free_port()
    home = tmp_path / "home"
    _write_config(home)
    released = threading.Event()
    launched: dict[str, Any] = {}
    messages: list[tuple[str, str, bool]] = []

    def _fake_launch(browser: Path, url: str, profile_dir: Path) -> _WindowProc:
        proc = _WindowProc(released)
        launched.update(browser=browser, url=url, profile_dir=profile_dir, proc=proc)
        return proc

    def _fake_watcher(proc: Any, existing: set[int], platform_name: str | None = None) -> desktop._ProcessWatcher:
        return desktop._ProcessWatcher(proc)

    monkeypatch.setattr(desktop, "find_browser", lambda: Path("/fake/browser"))
    monkeypatch.setattr(desktop, "launch_browser", _fake_launch)
    monkeypatch.setattr(desktop, "snapshot_windows", lambda: set())
    monkeypatch.setattr(desktop, "open_browser_watcher", _fake_watcher)
    monkeypatch.setattr(
        desktop, "show_message", lambda title, message, error=False: messages.append((title, message, error))
    )
    args = argparse.Namespace(home=str(home), host=None, port=port, file_port=file_port)
    result: dict[str, int] = {}

    def _desktop() -> None:
        result["code"] = desktop.run_desktop(args)

    worker = threading.Thread(target=_desktop, name="cubby-desktop-control-test", daemon=True)
    worker.start()
    try:
        assert _wait_status(port, lambda item: item["port"] == port)["mode"] == "local"
        to_lan = httpx.post(f"http://127.0.0.1:{port}/api/server/mode", json={"mode": "lan"}, timeout=5.0)
        assert to_lan.status_code == 200 and to_lan.json()["restarting"] is True
        assert _wait_status(port, lambda item: item["mode"] == "lan")["host"] == "0.0.0.0"
        assert launched["proc"].terminated is False, "模式切换不应关闭 WebUI 窗口"
        to_local = httpx.post(f"http://127.0.0.1:{port}/api/server/mode", json={"mode": "local"}, timeout=5.0)
        assert to_local.status_code == 200 and to_local.json()["restarting"] is True
        assert _wait_status(port, lambda item: item["mode"] == "local")["host"] == "127.0.0.1"
        assert launched["proc"].terminated is False
        shutdown = httpx.post(f"http://127.0.0.1:{port}/api/server/shutdown", json={}, timeout=5.0)
        assert shutdown.status_code == 200 and shutdown.json()["stopping"] is True
    finally:
        released.set()
        worker.join(timeout=20)
    assert result.get("code") == 0
    assert launched["proc"].terminated is True
    assert messages == []
    assert _wait_ports_closed(port, file_port) is True
    assert read_instance(home) is None
