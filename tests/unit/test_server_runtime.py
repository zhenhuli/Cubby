"""server_runtime 单元测试：uvicorn 启动句柄、ServiceSession 启停与 run_foreground 控制循环。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette

from cubby_library.config import load_config
from cubby_library.errors import CubbyError
from cubby_library.interfaces import server_runtime
from cubby_library.interfaces.instance import read_instance
from cubby_library.interfaces.server_control import ServerControl
from cubby_library.interfaces.server_runtime import ServiceSession, run_foreground, start_uvicorn


class _FakeServer:
    def __init__(self, config: Any, *, started: bool = True) -> None:
        self.config = config
        self.started = False
        self.should_exit = False
        self._started_target = started
        self.release = False

    def run(self) -> None:
        self.started = self._started_target
        if not self.started:
            return
        while not self.should_exit:
            import time

            time.sleep(0.002)


class _FakeHandle:
    def __init__(self, log: list[str], name: str) -> None:
        self.log = log
        self.name = name

    def stop(self) -> None:
        self.log.append(f"stop:{self.name}")


class _FakeContext:
    def __init__(self, home: Path, config: Any) -> None:
        self.home = home
        self.config = config
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


def test_start_uvicorn_success_and_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[_FakeServer] = []

    def _fake_server(config: Any) -> _FakeServer:
        server = _FakeServer(config)
        created.append(server)
        return server

    monkeypatch.setattr(server_runtime.uvicorn, "Server", _fake_server)
    app = Starlette()
    handle = start_uvicorn(app, "127.0.0.1", 9998, thread_name="t", label="文件通道", hint="检查端口")
    assert created[0].config.port == 9998
    assert created[0].config.access_log is False
    handle.stop()
    assert created[0].should_exit is True

    monkeypatch.setattr(server_runtime.uvicorn, "Server", lambda config: _FakeServer(config, started=False))
    with pytest.raises(CubbyError) as excinfo:
        start_uvicorn(app, "127.0.0.1", 9998, thread_name="t", label="文件通道", hint="检查端口")
    assert excinfo.value.code == "RUNTIME_UNAVAILABLE"
    assert "文件通道" in excinfo.value.message and excinfo.value.hint == "检查端口"


def _patch_session(monkeypatch: pytest.MonkeyPatch, *, fail_port: int | None = None) -> dict[str, Any]:
    log: list[str] = []
    state: dict[str, Any] = {"log": log, "contexts": []}

    def _build_context(home: Path, config: Any) -> _FakeContext:
        ctx = _FakeContext(home, config)
        state["contexts"].append(ctx)
        return ctx

    def _start(app: Any, host: str, port: int, **kwargs: Any) -> _FakeHandle:
        name = "file" if port == 8766 or kwargs.get("label") == "文件通道" else "main"
        log.append(f"start:{name}:{host}:{port}")
        if fail_port is not None and port == fail_port:
            raise CubbyError("RUNTIME_UNAVAILABLE", f"{kwargs.get('label')}启动失败", hint=str(kwargs.get("hint")))
        return _FakeHandle(log, name)

    monkeypatch.setattr(server_runtime, "build_context", _build_context)
    monkeypatch.setattr(server_runtime, "create_app", lambda context, control: (log.append("main_app"), object())[1])
    monkeypatch.setattr(server_runtime, "create_file_app", lambda context: (log.append("file_app"), object())[1])
    monkeypatch.setattr(server_runtime, "start_uvicorn", _start)
    return state


def test_service_session_start_writes_instance_and_stop_cleans_up(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state = _patch_session(monkeypatch)
    home = tmp_path / "home"
    config = load_config(home, env={})
    control = ServerControl()
    session = ServiceSession(home, config, control)
    assert session.home == home and session.config == config
    session.start()
    assert state["log"] == ["main_app", "file_app", "start:file:127.0.0.1:8766", "start:main:127.0.0.1:8765"]
    record = read_instance(home)
    assert record is not None
    assert (record.host, record.port, record.file_port, record.mode) == ("127.0.0.1", 8765, 8766, "local")
    session.stop()
    assert state["log"][-2:] == ["stop:main", "stop:file"]
    assert state["contexts"][0].closed == 1
    assert read_instance(home) is None
    session.stop()
    assert state["contexts"][0].closed == 1


def test_service_session_cleans_up_when_main_server_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_session(monkeypatch, fail_port=8765)
    home = tmp_path / "home"
    session = ServiceSession(home, load_config(home, env={}), ServerControl())
    with pytest.raises(CubbyError) as excinfo:
        session.start()
    assert excinfo.value.message == "主服务启动失败"
    assert state["log"][-2:] == ["start:main:127.0.0.1:8765", "stop:file"]
    assert state["contexts"][0].closed == 1
    assert read_instance(home) is None


def _patch_foreground(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"control": ServerControl(), "sessions": [], "log": [], "ready": []}

    class _FakeSession:
        def __init__(self, home: Path, config: Any, control: ServerControl) -> None:
            self.home = home
            self.config = config
            self.control = control
            self.stopped = 0
            state["sessions"].append(self)

        def start(self) -> None:
            state["log"].append(f"start:{self.config.server.host}")
            if state.get("fail_host") == self.config.server.host:
                raise CubbyError("RUNTIME_UNAVAILABLE", "切换后启动失败")

        def stop(self) -> None:
            self.stopped += 1
            state["log"].append(f"stop:{self.config.server.host}")

    monkeypatch.setattr(server_runtime, "ServiceSession", _FakeSession)
    monkeypatch.setattr(server_runtime, "ServerControl", lambda: state["control"])
    return state


def test_run_foreground_stop_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_foreground(monkeypatch)
    state["control"].request_stop()
    home = tmp_path / "home"
    config = load_config(home, env={})
    code = run_foreground(home, config, on_ready=lambda cfg: state["ready"].append(cfg.server.host))
    assert code == 0
    assert state["log"] == ["start:127.0.0.1", "stop:127.0.0.1"]
    assert state["ready"] == ["127.0.0.1"]


def test_run_foreground_restarts_on_mode_switch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_foreground(monkeypatch)
    state["control"].request_mode("lan")
    state["control"].request_stop()
    home = tmp_path / "home"
    code = run_foreground(home, load_config(home, env={}), on_ready=lambda cfg: state["ready"].append(cfg.server.host))
    assert code == 0
    assert [session.config.server.host for session in state["sessions"]] == ["127.0.0.1", "0.0.0.0"]
    assert state["log"] == ["start:127.0.0.1", "stop:127.0.0.1", "start:0.0.0.0", "stop:0.0.0.0"]
    assert state["ready"] == ["127.0.0.1", "0.0.0.0"]
    assert state["sessions"][0].stopped == 1 and state["sessions"][1].stopped == 1


def test_run_foreground_same_mode_keeps_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_foreground(monkeypatch)
    state["control"].request_mode("local")
    state["control"].request_stop()
    home = tmp_path / "home"
    code = run_foreground(home, load_config(home, env={}))
    assert code == 0
    assert len(state["sessions"]) == 1
    assert state["log"] == ["start:127.0.0.1", "stop:127.0.0.1"]


def test_run_foreground_keyboard_interrupt_and_restart_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_foreground(monkeypatch)

    def _interrupt(timeout: float | None = None) -> Any:
        raise KeyboardInterrupt

    monkeypatch.setattr(state["control"], "wait", _interrupt)
    home = tmp_path / "home"
    assert run_foreground(home, load_config(home, env={})) == 0
    assert state["sessions"][0].stopped == 1

    state2 = _patch_foreground(monkeypatch)
    state2["fail_host"] = "0.0.0.0"
    state2["control"].request_mode("lan")
    with pytest.raises(CubbyError) as excinfo:
        run_foreground(home, load_config(home, env={}))
    assert excinfo.value.message == "切换后启动失败"
    assert state2["sessions"][0].stopped == 1
