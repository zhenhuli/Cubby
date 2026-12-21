"""运行模式与在线切换单元测试：host 映射、配置持久化、监听重建、回滚与并发保护。"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.interfaces.server_runtime import (
    ServerModeController,
    ServerRuntime,
    host_for_mode,
    lan_addresses,
    mode_for_host,
    persist_server_host,
    public_url,
)


class _Handle:
    def __init__(self, log: list[str], name: str, host: str) -> None:
        self.log = log
        self.name = name
        self.host = host
        self.stopped = False

    def stop(self) -> None:
        if not self.stopped:
            self.stopped = True
            self.log.append(f"stop:{self.name}:{self.host}")


def _wait_until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("等待条件超时")


def test_mode_and_host_mapping_and_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    assert mode_for_host("127.0.0.1") == "local"
    assert mode_for_host(" localhost ") == "local"
    assert mode_for_host("::1") == "local"
    assert mode_for_host("0.0.0.0") == "lan"
    assert mode_for_host("192.168.1.5") == "lan"
    assert host_for_mode("local") == "127.0.0.1"
    assert host_for_mode("lan") == "0.0.0.0"
    with pytest.raises(CubbyError) as excinfo:
        host_for_mode("bridge")
    assert excinfo.value.code == "INVALID_ARGUMENT"
    assert public_url(None) is None
    assert public_url("  ") is None
    assert public_url("cubby.example.com") == "http://cubby.example.com/"
    assert public_url("https://cubby.example.com/") == "https://cubby.example.com/"

    class _Info:
        pass

    monkeypatch.setattr(
        "cubby_library.interfaces.server_runtime.socket.gethostbyname_ex",
        lambda _name: (
            "host",
            [],
            ["127.0.0.1", "169.254.1.1", "28.0.0.1", "172.28.96.1", "10.0.0.2", "192.168.1.15", "192.168.1.15"],
        ),
    )
    assert lan_addresses() == ["192.168.1.15"]
    monkeypatch.setattr(
        "cubby_library.interfaces.server_runtime.socket.gethostbyname_ex",
        lambda _name: ("host", [], ["172.28.96.1", "10.0.0.2"]),
    )
    assert lan_addresses() == ["10.0.0.2"]
    monkeypatch.setattr(
        "cubby_library.interfaces.server_runtime.socket.gethostbyname_ex",
        lambda _name: ("host", [], ["172.28.96.1"]),
    )
    assert lan_addresses() == ["172.28.96.1"]
    monkeypatch.setattr(
        "cubby_library.interfaces.server_runtime.socket.gethostbyname_ex",
        lambda _name: ("host", [], ["28.0.0.1", "169.254.1.1", "not-an-ip"]),
    )
    assert lan_addresses() == []

    def _fail(_name: str) -> Any:
        raise OSError("no resolver")

    monkeypatch.setattr("cubby_library.interfaces.server_runtime.socket.gethostbyname_ex", _fail)
    assert lan_addresses() == []


def test_persist_server_host_merges_and_validates(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    persist_server_host(home, "0.0.0.0")
    data = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
    assert data == {"server": {"host": "0.0.0.0"}}

    (home / "config" / "cubby.json").write_text(
        json.dumps({"server": {"host": "127.0.0.1", "port": 9000, "file_port": 9001}, "models": {"dir": "x"}}),
        encoding="utf-8",
    )
    persist_server_host(home, "0.0.0.0")
    data = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
    assert data["server"] == {"host": "0.0.0.0", "port": 9000, "file_port": 9001}
    assert data["models"] == {"dir": "x"}
    assert not list((home / "config").glob("*.tmp"))

    (home / "config" / "cubby.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        persist_server_host(home, "127.0.0.1")
    assert excinfo.value.code == "CONFIG_ERROR"
    (home / "config" / "cubby.json").write_text(json.dumps({"server": "oops"}), encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        persist_server_host(home, "127.0.0.1")
    assert excinfo.value.code == "CONFIG_ERROR"


def _runtime_with_log(
    log: list[str],
    *,
    fail_main: Callable[[str], bool] | None = None,
    fail_file: Callable[[str], bool] | None = None,
) -> ServerRuntime:
    def start_file(_app: Any, host: str, port: int) -> _Handle:
        log.append(f"start:file:{host}:{port}")
        if fail_file is not None and fail_file(host):
            raise CubbyError("RUNTIME_UNAVAILABLE", "文件通道启动失败", hint="检查文件端口")
        return _Handle(log, "file", host)

    def start_main(_app: Any, host: str, port: int) -> _Handle:
        log.append(f"start:main:{host}:{port}")
        if fail_main is not None and fail_main(host):
            raise CubbyError("RUNTIME_UNAVAILABLE", "主服务启动失败", hint="检查主端口")
        return _Handle(log, "main", host)

    return ServerRuntime(
        main_app=object(),  # type: ignore[arg-type]
        file_app=object(),  # type: ignore[arg-type]
        host="127.0.0.1",
        port=8765,
        file_port=8766,
        start_main=start_main,
        start_file=start_file,
    )


def test_runtime_start_rebind_and_stop_order() -> None:
    log: list[str] = []
    runtime = _runtime_with_log(log)
    runtime.start()
    assert log == ["start:file:127.0.0.1:8766", "start:main:127.0.0.1:8765"]
    assert runtime.current_host == "127.0.0.1"
    runtime.rebind("0.0.0.0")
    assert log == [
        "start:file:127.0.0.1:8766",
        "start:main:127.0.0.1:8765",
        "stop:main:127.0.0.1",
        "stop:file:127.0.0.1",
        "start:file:0.0.0.0:8766",
        "start:main:0.0.0.0:8765",
    ]
    assert runtime.current_host == "0.0.0.0"
    runtime.rebind("0.0.0.0")
    assert log[-1] == "start:main:0.0.0.0:8765"
    runtime.stop()
    assert log[-2:] == ["stop:main:0.0.0.0", "stop:file:0.0.0.0"]


def test_runtime_start_failure_cleans_up_file_handle() -> None:
    log: list[str] = []
    runtime = _runtime_with_log(log, fail_main=lambda _host: True)
    with pytest.raises(CubbyError, match="主服务启动失败"):
        runtime.start()
    assert log == [
        "start:file:127.0.0.1:8766",
        "start:main:127.0.0.1:8765",
        "stop:file:127.0.0.1",
    ]
    runtime.stop()
    assert log[-1] == "stop:file:127.0.0.1"


def test_runtime_rebind_failure_restores_old_host() -> None:
    log: list[str] = []
    attempts = {"lan": 0}

    def fail_main(host: str) -> bool:
        if host == "0.0.0.0":
            attempts["lan"] += 1
            return True
        return False

    runtime = _runtime_with_log(log, fail_main=fail_main)
    runtime.start()
    log.clear()
    with pytest.raises(CubbyError, match="主服务启动失败"):
        runtime.rebind("0.0.0.0")
    assert runtime.current_host == "127.0.0.1"
    assert attempts["lan"] == 1
    assert log == [
        "stop:main:127.0.0.1",
        "stop:file:127.0.0.1",
        "start:file:0.0.0.0:8766",
        "start:main:0.0.0.0:8765",
        "stop:file:0.0.0.0",
        "start:file:127.0.0.1:8766",
        "start:main:127.0.0.1:8765",
    ]
    log.clear()
    runtime.stop()
    assert log == ["stop:main:127.0.0.1", "stop:file:127.0.0.1"]


def test_runtime_rebind_rollback_failure_reports_unrecoverable() -> None:
    log: list[str] = []
    state = {"started_once": False}

    def fail_main(host: str) -> bool:
        if host == "0.0.0.0":
            return True
        if state["started_once"]:
            return True
        state["started_once"] = True
        return False

    runtime = _runtime_with_log(log, fail_main=fail_main)
    runtime.start()
    with pytest.raises(CubbyError) as excinfo:
        runtime.rebind("0.0.0.0")
    assert excinfo.value.code == "RUNTIME_UNAVAILABLE"
    assert "原模式也未能恢复" in excinfo.value.message
    assert runtime.current_host == "127.0.0.1"


def _controller(home: Path, *, apply: Callable[[str], None] | None = None, delay: float = 0.0) -> ServerModeController:
    controller = ServerModeController(
        home=home,
        host="127.0.0.1",
        port=8765,
        file_port=8766,
        public_host="https://cubby.example.com",
        lan_addresses_provider=lambda: ["192.168.1.5"],
        switch_delay=delay,
    )
    if apply is not None:
        controller.attach(apply)
    return controller


def test_controller_snapshot_and_switch_roundtrip(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    (home / "config" / "cubby.json").write_text(
        json.dumps({"server": {"host": "127.0.0.1", "port": 9000, "file_port": 9001, "open_browser": False}}),
        encoding="utf-8",
    )
    applied: list[str] = []
    controller = _controller(home, apply=applied.append)
    snap = controller.snapshot()
    assert snap == {
        "mode": "local",
        "host": "127.0.0.1",
        "port": 8765,
        "file_port": 8766,
        "local_url": "http://127.0.0.1:8765/",
        "lan_urls": ["http://192.168.1.5:8765/"],
        "public_url": "https://cubby.example.com/",
        "switchable": True,
        "pending_mode": None,
        "last_error": None,
    }
    result = controller.request_switch("lan")
    assert result["ok"] is True and result["changed"] is True and result["pending_mode"] == "lan"
    _wait_until(lambda: controller.snapshot()["mode"] == "lan" and controller.snapshot()["pending_mode"] is None)
    assert applied == ["0.0.0.0"]
    assert controller.current_mode() == "lan"
    data = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
    assert data["server"] == {"host": "0.0.0.0", "port": 9000, "file_port": 9001, "open_browser": False}
    back = controller.request_switch("local")
    assert back["changed"] is True
    _wait_until(lambda: controller.snapshot()["mode"] == "local" and controller.snapshot()["pending_mode"] is None)
    assert applied == ["0.0.0.0", "127.0.0.1"]
    data = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
    assert data["server"]["host"] == "127.0.0.1"


def test_controller_same_mode_persists_without_apply(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    applied: list[str] = []
    controller = _controller(home, apply=applied.append)
    result = controller.request_switch("local")
    assert result["ok"] is True and result["changed"] is False and result["mode"] == "local"
    assert applied == []
    data = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
    assert data["server"]["host"] == "127.0.0.1"


def test_controller_requires_attach_and_rejects_invalid_mode(tmp_path: Path) -> None:
    controller = _controller(tmp_path / "home")
    with pytest.raises(CubbyError) as excinfo:
        controller.request_switch("lan")
    assert excinfo.value.code == "RUNTIME_UNAVAILABLE"
    with pytest.raises(CubbyError) as excinfo:
        controller.request_switch("bridge")
    assert excinfo.value.code == "INVALID_ARGUMENT"


def test_controller_failure_rolls_back_config_and_reports_error(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    (home / "config" / "cubby.json").write_text(json.dumps({"server": {"host": "127.0.0.1"}}), encoding="utf-8")

    def failing_apply(_host: str) -> None:
        raise CubbyError("RUNTIME_UNAVAILABLE", "主服务启动失败", hint="检查端口是否被占用")

    controller = _controller(home, apply=failing_apply)
    result = controller.request_switch("lan")
    assert result["pending_mode"] == "lan"
    _wait_until(lambda: controller.snapshot()["pending_mode"] is None)
    snap = controller.snapshot()
    assert snap["mode"] == "local" and snap["host"] == "127.0.0.1"
    assert snap["last_error"] == "切换到局域网模式失败：主服务启动失败（检查端口是否被占用），已恢复原模式"
    data = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
    assert data["server"]["host"] == "127.0.0.1"


def test_controller_unexpected_failure_message(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()

    def failing_apply(_host: str) -> None:
        raise RuntimeError("boom")

    controller = _controller(home, apply=failing_apply)
    controller.request_switch("lan")
    _wait_until(lambda: controller.snapshot()["pending_mode"] is None)
    snap = controller.snapshot()
    assert snap["last_error"] == "切换到局域网模式失败，已恢复原模式；请稍后重试"
    assert json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))["server"]["host"] == "127.0.0.1"


def test_controller_reports_unrecoverable_rollback(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()

    def failing_apply(_host: str) -> None:
        raise CubbyError("RUNTIME_UNAVAILABLE", "切换运行模式失败，原模式也未能恢复；请重启 Cubby")

    controller = _controller(home, apply=failing_apply)
    controller.request_switch("lan")
    _wait_until(lambda: controller.snapshot()["pending_mode"] is None)
    snap = controller.snapshot()
    assert snap["last_error"] == "切换到局域网模式失败：切换运行模式失败，原模式也未能恢复；请重启 Cubby"


def test_controller_conflict_while_switching(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    entered = threading.Event()
    release = threading.Event()

    def blocking_apply(_host: str) -> None:
        entered.set()
        assert release.wait(timeout=3.0)

    controller = _controller(home, apply=blocking_apply)
    controller.request_switch("lan")
    assert entered.wait(timeout=3.0)
    with pytest.raises(CubbyError) as excinfo:
        controller.request_switch("local")
    assert excinfo.value.code == "CONFLICT"
    release.set()
    _wait_until(lambda: controller.snapshot()["mode"] == "lan" and controller.snapshot()["pending_mode"] is None)
    assert controller.current_mode() == "lan"
