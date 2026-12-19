"""桌面模式集成测试：真实启动主服务与文件通道，窗口关闭（浏览器进程退出）后服务停止、端口释放。"""

from __future__ import annotations

import argparse
import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from cubby_library.interfaces import desktop

ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _health_service(port: int) -> str | None:
    try:
        response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=1.0)
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    return str(payload.get("service")) if isinstance(payload, dict) else None


def _wait_port_closed(port: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _port_open(port):
            return True
        time.sleep(0.05)
    return False


def _write_config(home: Path) -> None:
    config_dir = home / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "cubby.json").write_text(json.dumps({"vector": {"mode": "off"}}), encoding="utf-8")


def test_desktop_real_lifecycle_and_single_instance(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    port = _free_port()
    file_port = _free_port()
    home = tmp_path / "home"
    _write_config(home)
    launched: dict[str, Any] = {}
    released = threading.Event()
    entered = threading.Event()
    messages: list[tuple[str, str, bool]] = []

    class _BlockingProc:
        def wait(self) -> int:
            entered.set()
            assert released.wait(timeout=20)
            return 0

        def terminate(self) -> None:
            released.set()

    def _fake_launch(browser: Path, url: str, profile_dir: Path) -> _BlockingProc:
        launched.update(browser=browser, url=url, profile_dir=profile_dir)
        return _BlockingProc()

    def _fake_wait(proc: Any, existing: set[int]) -> None:
        proc.wait()

    monkeypatch.setattr(desktop, "find_browser", lambda: Path("/fake/browser"))
    monkeypatch.setattr(desktop, "launch_browser", _fake_launch)
    monkeypatch.setattr(desktop, "snapshot_windows", lambda: set())
    monkeypatch.setattr(desktop, "wait_browser_window", _fake_wait)
    monkeypatch.setattr(
        desktop, "show_message", lambda title, message, error=False: messages.append((title, message, error))
    )
    args = argparse.Namespace(home=str(home), host="127.0.0.1", port=port, file_port=file_port)
    result: dict[str, int] = {}

    def _run() -> None:
        result["code"] = desktop.run_desktop(args)

    worker = threading.Thread(target=_run, name="cubby-desktop-test", daemon=True)
    worker.start()
    assert entered.wait(timeout=20), "桌面会话未启动"
    try:
        assert _health_service(port) == "cubby"
        assert _health_service(file_port) == "cubby"
        assert desktop.is_cubby_running(port) is True
        assert launched["browser"] == Path("/fake/browser")
        assert launched["profile_dir"] == home / "data" / "desktop-profile"
        url = str(launched["url"])
        assert url.startswith(f"http://127.0.0.1:{port}/#host-token=cb_"), url
        assert "#host-token=" in url and url.rsplit("#host-token=", 1)[1]
        assert "cb_" not in url.split("#host-token=", 1)[0]
        # 注入的 fragment 令牌可直接换取主人会话（--app 窗口自动登录的等价流程）
        injected = url.rsplit("#host-token=", 1)[1]
        login = httpx.post(f"http://127.0.0.1:{port}/api/login", json={"token": injected}, timeout=5.0)
        assert login.status_code == 200 and login.json()["is_host"] is True
        assert "cubby_session=" in login.headers.get("set-cookie", "")
        # 已有实例在运行时再次启动只提示，不再拉起新窗口
        assert desktop.run_desktop(args) == 0
        assert messages == [("Cubby", "Cubby 已在运行，无需重复启动。", False)]
    finally:
        released.set()
        worker.join(timeout=20)
    assert result.get("code") == 0
    assert _wait_port_closed(port) is True
    assert _wait_port_closed(file_port) is True
    assert desktop.is_cubby_running(port) is False
