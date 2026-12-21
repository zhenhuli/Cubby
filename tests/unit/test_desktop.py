"""桌面模式单元测试：浏览器发现、应用窗口参数、单实例探测、消息框与生命周期。"""

from __future__ import annotations

import argparse
import ctypes
import io
import os
import subprocess
import sys
import tomllib
import types
from pathlib import Path
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.interfaces import cli, desktop

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _clear_cubby_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CUBBY_ENV", raising=False)


class _FakeHandle:
    def __init__(self, log: list[str], name: str) -> None:
        self.log = log
        self.name = name
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True
        self.log.append(f"stop:{self.name}")


class _FakeProc:
    def __init__(self, log: list[str], *, wait_error: BaseException | None = None) -> None:
        self.log = log
        self.wait_error = wait_error
        self.terminated = False

    def wait(self) -> int:
        self.log.append("wait")
        if self.wait_error is not None:
            raise self.wait_error
        return 0

    def terminate(self) -> None:
        self.terminated = True
        self.log.append("terminate")


class _FakeTokenService:
    def ensure_host_token(self) -> Any:
        return types.SimpleNamespace(secret="cb_" + "a" * 43)


class _FakeContext:
    def __init__(self, home: Path, log: list[str]) -> None:
        self.home = home
        self.log = log
        self.token_service = _FakeTokenService()

    def close(self) -> None:
        self.log.append("context.close")


class _FakeUvicornServer:
    def __init__(self, config: Any, *, started: bool = True) -> None:
        self.config = config
        self.started = False
        self.should_exit = False
        self._started_target = started

    def run(self) -> None:
        self.started = self._started_target


def test_browser_candidates_prefer_edge_on_windows_and_chrome_on_macos() -> None:
    win_env = {"ProgramFiles(x86)": "/pf86", "ProgramFiles": "/pf", "LOCALAPPDATA": "/local"}
    win = desktop.browser_candidates("win32", win_env)
    assert win[0] == Path("/pf86") / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    assert Path("/pf") / "Google" / "Chrome" / "Application" / "chrome.exe" in win
    assert len(win) == 6
    mac_env = {"HOME": "/Users/tester"}
    mac = desktop.browser_candidates("darwin", mac_env)
    assert mac[0] == Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    assert Path("/Users/tester/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge") in mac
    assert desktop.browser_candidates("linux", {}) == []


def test_find_browser_returns_first_existing_candidate() -> None:
    env = {"ProgramFiles(x86)": "/pf86", "ProgramFiles": "/pf", "LOCALAPPDATA": "/local"}
    wanted = Path("/pf") / "Google" / "Chrome" / "Application" / "chrome.exe"
    assert desktop.find_browser("win32", env, exists=lambda path: path == wanted) == wanted
    assert desktop.find_browser("win32", env, exists=lambda path: False) is None
    assert desktop.find_browser("linux", {}, exists=lambda path: True) is None
    assert desktop.find_browser("darwin", {"HOME": "/Users/tester"}, exists=lambda path: True) is not None


def test_browser_args_and_launch_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    args = desktop.browser_args(Path("/browser"), "http://127.0.0.1:8765/", profile)
    assert args[0] == str(Path("/browser"))
    assert "--app=http://127.0.0.1:8765/" in args
    assert f"--user-data-dir={profile}" in args
    assert "--no-first-run" in args and "--disable-background-mode" in args

    captured: list[tuple[list[str], dict[str, Any]]] = []

    class _FakePopen:
        def __init__(self, cmd: list[str], **kwargs: Any) -> None:
            captured.append((cmd, kwargs))

    monkeypatch.setattr(desktop.subprocess, "Popen", _FakePopen)
    target = tmp_path / "p2"
    desktop.launch_browser(Path("/browser"), "http://127.0.0.1:8765/", target)
    assert target.is_dir()
    assert captured[0][0][1] == "--app=http://127.0.0.1:8765/"
    if os.name == "nt":
        assert captured[0][1]["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        assert "creationflags" not in captured[0][1]


def test_is_cubby_running(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Response:
        def __init__(self, body: bytes) -> None:
            self.body = body

        def read(self) -> bytes:
            return self.body

        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    monkeypatch.setattr(desktop.urllib.request, "urlopen", lambda url, timeout: _Response(b'{"service": "cubby"}'))
    assert desktop.is_cubby_running(8765) is True
    monkeypatch.setattr(desktop.urllib.request, "urlopen", lambda url, timeout: _Response(b'{"service": "other"}'))
    assert desktop.is_cubby_running(8765) is False

    def _boom(url: str, timeout: float) -> Any:
        raise OSError("refused")

    monkeypatch.setattr(desktop.urllib.request, "urlopen", _boom)
    assert desktop.is_cubby_running(8765) is False


def test_show_message_uses_tk_and_falls_back(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    events: list[tuple[str, str, str]] = []
    root = types.SimpleNamespace(
        withdraw=lambda: events.append(("withdraw", "", "")),
        destroy=lambda: events.append(("destroy", "", "")),
    )
    fake_tk = types.ModuleType("tkinter")
    fake_tk.Tk = lambda: root  # type: ignore[attr-defined]
    fake_mb = types.ModuleType("tkinter.messagebox")
    fake_mb.showinfo = lambda title, message, parent=None: events.append(("info", title, message))  # type: ignore[attr-defined]
    fake_mb.showerror = lambda title, message, parent=None: events.append(("error", title, message))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "tkinter", fake_tk)
    monkeypatch.setitem(sys.modules, "tkinter.messagebox", fake_mb)
    desktop.show_message("Cubby", "已在运行")
    desktop.show_message("Cubby", "出错了", error=True)
    assert events == [
        ("withdraw", "", ""),
        ("info", "Cubby", "已在运行"),
        ("destroy", "", ""),
        ("withdraw", "", ""),
        ("error", "Cubby", "出错了"),
        ("destroy", "", ""),
    ]
    monkeypatch.setitem(sys.modules, "tkinter", None)
    desktop.show_message("Cubby", "兜底", error=True)
    assert "Cubby：兜底" in capsys.readouterr().err


def test_start_main_server_success_and_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    created: list[_FakeUvicornServer] = []

    def _fake_server(config: Any) -> _FakeUvicornServer:
        server = _FakeUvicornServer(config)
        created.append(server)
        return server

    monkeypatch.setattr(cli.uvicorn, "Server", _fake_server)
    app = cli.create_app(tmp_path / "home")
    handle = desktop.start_main_server(app, "127.0.0.1", 9995)
    assert created[0].config.port == 9995
    assert created[0].config.access_log is False
    assert created[0].config.proxy_headers is False
    assert created[0].started is True
    handle.stop()
    assert created[0].should_exit is True

    monkeypatch.setattr(cli.uvicorn, "Server", lambda config: _FakeUvicornServer(config, started=False))
    with pytest.raises(CubbyError) as excinfo:
        desktop.start_main_server(app, "127.0.0.1", 9995)
    assert excinfo.value.code == "RUNTIME_UNAVAILABLE"


def _patch_session(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    host: str = "127.0.0.1",
    wait_error: BaseException | None = None,
    launch_error: BaseException | None = None,
    file_error: CubbyError | None = None,
    main_error: CubbyError | None = None,
) -> tuple[dict[str, Any], list[str]]:
    home = tmp_path / "home"
    log: list[str] = []
    state: dict[str, Any] = {
        "home": home,
        "log": log,
        "file_handle": _FakeHandle(log, "file"),
        "main_handle": _FakeHandle(log, "main"),
        "proc": _FakeProc(log, wait_error=wait_error),
        "messages": [],
        "launched": {},
    }
    context = _FakeContext(home, log)
    state["context"] = context

    monkeypatch.setattr(desktop, "is_cubby_running", lambda port: False)
    monkeypatch.setattr(desktop, "find_browser", lambda: Path("/browser"))
    monkeypatch.setattr(desktop, "snapshot_windows", lambda: {7, 8})
    monkeypatch.setattr(desktop, "build_context", lambda h, c: context)
    monkeypatch.setattr(desktop, "create_file_app", lambda context: (log.append("file_app"), object())[1])
    monkeypatch.setattr(
        desktop,
        "create_app",
        lambda context=None, mode_controller=None: (log.append("main_app"), object())[1],
    )
    monkeypatch.setattr(
        desktop,
        "show_message",
        lambda title, message, error=False: state["messages"].append((title, message, error)),
    )

    def _start_file(app: Any, bind_host: str, port: int) -> _FakeHandle:
        log.append(f"start:file:{bind_host}:{port}")
        if file_error is not None:
            raise file_error
        return state["file_handle"]

    def _start_main(app: Any, bind_host: str, port: int) -> _FakeHandle:
        log.append(f"start:main:{bind_host}:{port}")
        if main_error is not None:
            raise main_error
        return state["main_handle"]

    def _launch(browser: Path, url: str, profile_dir: Path) -> _FakeProc:
        state["launched"] = {"browser": browser, "url": url, "profile_dir": profile_dir}
        log.append("launch")
        if launch_error is not None:
            raise launch_error
        return state["proc"]

    monkeypatch.setattr(cli, "start_file_server", _start_file)
    monkeypatch.setattr(desktop, "start_main_server", _start_main)
    monkeypatch.setattr(desktop, "launch_browser", _launch)

    def _wait(proc: Any, existing: set[int]) -> None:
        state["wait_args"] = {"proc": proc, "existing": set(existing)}
        log.append("wait")
        if wait_error is not None:
            raise wait_error

    monkeypatch.setattr(desktop, "wait_browser_window", _wait)
    state["args"] = argparse.Namespace(home=str(home), host=host, port=9123, file_port=9124)
    return state, log


def test_run_desktop_opens_window_and_stops_on_close(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state, log = _patch_session(monkeypatch, tmp_path)
    assert desktop.run_desktop(state["args"]) == 0
    home = state["home"]
    assert state["launched"] == {
        "browser": Path("/browser"),
        "url": "http://127.0.0.1:9123/#host-token=cb_" + "a" * 43,
        "profile_dir": home / "data" / "desktop-profile",
    }
    assert log == [
        "file_app",
        "main_app",
        "start:file:127.0.0.1:9124",
        "start:main:127.0.0.1:9123",
        "launch",
        "wait",
        "stop:main",
        "stop:file",
        "context.close",
    ]
    assert state["wait_args"] == {"proc": state["proc"], "existing": {7, 8}}
    assert state["file_handle"].stopped and state["main_handle"].stopped


def test_wait_new_window_skips_existing_and_wrong_class(monkeypatch: pytest.MonkeyPatch) -> None:
    windows = {
        1: ("其他窗口", "Chrome_WidgetWin_1"),
        2: ("Cubby", "Chrome_WidgetWin_1"),
        3: ("Cubby", "Chrome_WidgetWin_1"),
    }
    monkeypatch.setattr(desktop, "_window_title", lambda hwnd: windows[hwnd][0])
    monkeypatch.setattr(desktop, "_window_class", lambda hwnd: windows[hwnd][1])
    monkeypatch.setattr(desktop, "_enum_visible_windows", lambda visit: [visit(hwnd) for hwnd in windows])
    assert desktop._wait_new_window("Cubby", {2}, timeout=1.0) == 3
    windows[3] = ("Cubby", "OtherClass")
    assert desktop._wait_new_window("Cubby", {2}, timeout=1.0) is None
    assert desktop._wait_new_window("Cubby", {2}, timeout=0.0) is None


def test_wait_windows_window_waits_until_window_destroyed(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeUser32:
        def __init__(self) -> None:
            self.calls = 0

        def IsWindow(self, hwnd: int) -> bool:
            self.calls += 1
            return self.calls < 3

    fake = _FakeUser32()
    sleeps: list[float] = []
    monkeypatch.setattr(desktop, "_user32", lambda: fake)
    monkeypatch.setattr(desktop, "_wait_new_window", lambda title, existing, timeout: 55)
    monkeypatch.setattr(desktop.time, "sleep", lambda seconds: sleeps.append(seconds))
    desktop._wait_windows_window({1})
    assert sleeps == [0.25, 0.25]

    monkeypatch.setattr(desktop, "_wait_new_window", lambda title, existing, timeout: None)
    with pytest.raises(OSError, match="桌面窗口未能打开"):
        desktop._wait_windows_window(set())


def test_require_win32_attr_reports_unsupported_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)
    with pytest.raises(OSError, match="不支持 Windows 窗口跟踪"):
        desktop._require_win32_attr("WinDLL")


def test_wait_browser_window_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    if os.name == "nt":
        seen: list[set[int]] = []
        monkeypatch.setattr(desktop, "_wait_windows_window", lambda existing: seen.append(set(existing)))
        proc = _FakeProc([])
        desktop.wait_browser_window(proc, {9})
        assert seen == [{9}]
        assert proc.log == []
    else:
        proc = _FakeProc([])
        desktop.wait_browser_window(proc, {9})
        assert proc.log == ["wait"]
        proc_err = _FakeProc([], wait_error=KeyboardInterrupt())
        with pytest.raises(KeyboardInterrupt):
            desktop.wait_browser_window(proc_err, set())


def test_run_desktop_lan_host_still_opens_loopback_window(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state, _log = _patch_session(monkeypatch, tmp_path, host="0.0.0.0")
    assert desktop.run_desktop(state["args"]) == 0
    assert state["launched"]["url"] == "http://127.0.0.1:9123/#host-token=cb_" + "a" * 43
    assert "start:file:0.0.0.0:9124" in state["log"]


def test_run_desktop_already_running(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    messages: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(desktop, "is_cubby_running", lambda port: True)
    monkeypatch.setattr(
        desktop, "show_message", lambda title, message, error=False: messages.append((title, message, error))
    )
    monkeypatch.setattr(desktop, "build_context", lambda *args, **kwargs: pytest.fail("不应启动服务"))
    args = argparse.Namespace(home=str(tmp_path / "home"), host=None, port=None, file_port=None)
    assert desktop.run_desktop(args) == 0
    assert messages == [("Cubby", "Cubby 已在运行，无需重复启动。", False)]


def test_run_desktop_without_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    messages: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(desktop, "is_cubby_running", lambda port: False)
    monkeypatch.setattr(desktop, "find_browser", lambda: None)
    monkeypatch.setattr(
        desktop, "show_message", lambda title, message, error=False: messages.append((title, message, error))
    )
    args = argparse.Namespace(home=str(tmp_path / "home"), host=None, port=None, file_port=None)
    assert desktop.run_desktop(args) == 1
    assert len(messages) == 1 and messages[0][2] is True
    assert "Edge" in messages[0][1] and "Chrome" in messages[0][1]


def test_run_desktop_reports_config_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    (home / "config" / "cubby.json").write_text('{"unknown": 1}', encoding="utf-8")
    messages: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(
        desktop, "show_message", lambda title, message, error=False: messages.append((title, message, error))
    )
    args = argparse.Namespace(home=str(home), host=None, port=None, file_port=None)
    assert desktop.run_desktop(args) == 1
    assert "启动失败" in messages[0][1] and messages[0][2] is True


def test_run_desktop_reports_context_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    messages: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(desktop, "is_cubby_running", lambda port: False)
    monkeypatch.setattr(desktop, "find_browser", lambda: Path("/browser"))
    monkeypatch.setattr(
        desktop, "show_message", lambda title, message, error=False: messages.append((title, message, error))
    )

    def _broken_context(home: Path, config: Any) -> Any:
        raise CubbyError("STORAGE_ERROR", "数据库损坏", hint="恢复备份")

    monkeypatch.setattr(desktop, "build_context", _broken_context)
    args = argparse.Namespace(home=str(tmp_path / "home"), host=None, port=None, file_port=None)
    assert desktop.run_desktop(args) == 1
    assert "数据库损坏" in messages[0][1] and "恢复备份" in messages[0][1]


def test_run_desktop_cleans_up_when_file_channel_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state, log = _patch_session(
        monkeypatch, tmp_path, file_error=CubbyError("RUNTIME_UNAVAILABLE", "文件通道启动失败", hint="检查文件端口")
    )
    assert desktop.run_desktop(state["args"]) == 1
    assert log[-1] == "context.close"
    assert "启动失败" in state["messages"][0][1] and "检查文件端口" in state["messages"][0][1]


def test_run_desktop_cleans_up_when_main_server_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state, log = _patch_session(
        monkeypatch, tmp_path, main_error=CubbyError("RUNTIME_UNAVAILABLE", "主服务启动失败", hint="检查主端口")
    )
    assert desktop.run_desktop(state["args"]) == 1
    assert log == [
        "file_app",
        "main_app",
        "start:file:127.0.0.1:9124",
        "start:main:127.0.0.1:9123",
        "stop:file",
        "context.close",
    ]
    assert state["file_handle"].stopped is True
    assert state["main_handle"].stopped is False


def test_run_desktop_cleans_up_when_launch_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state, log = _patch_session(monkeypatch, tmp_path, launch_error=OSError("浏览器无法启动"))
    assert desktop.run_desktop(state["args"]) == 1
    assert state["file_handle"].stopped and state["main_handle"].stopped
    assert log[-3:] == ["stop:main", "stop:file", "context.close"]
    assert "启动桌面窗口失败" in state["messages"][0][1]


def test_run_desktop_keyboard_interrupt_terminates_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state, log = _patch_session(monkeypatch, tmp_path, wait_error=KeyboardInterrupt())
    assert desktop.run_desktop(state["args"]) == 130
    assert state["proc"].terminated is True
    assert log[-4:] == ["terminate", "stop:main", "stop:file", "context.close"]


def test_pyproject_declares_windowless_gui_entry() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["scripts"]["cubby"] == "cubby_library.interfaces.cli:main"
    assert data["project"]["gui-scripts"]["cubbyw"] == "cubby_library.interfaces.desktop:gui_main"


def test_gui_main_runs_desktop_with_or_without_subcommand(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[argparse.Namespace] = []
    monkeypatch.setattr(desktop, "run_desktop", lambda args: captured.append(args) or 0)
    assert desktop.gui_main([]) == 0
    assert (
        desktop.gui_main(["desktop", "--home", "/tmp/h", "--host", "0.0.0.0", "--port", "9000", "--file-port", "9001"])
        == 0
    )
    assert captured[0].home is None and captured[0].host is None and captured[0].port is None
    assert captured[1] == argparse.Namespace(home="/tmp/h", host="0.0.0.0", port=9000, file_port=9001)


def test_gui_main_help_and_invalid_args_show_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    messages: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(
        desktop, "show_message", lambda title, message, error=False: messages.append((title, message, error))
    )
    monkeypatch.setattr(desktop, "run_desktop", lambda _args: 0)
    assert desktop.gui_main(["--help"]) == 0
    assert messages[0][0] == "Cubby" and "cubbyw" in messages[0][1] and messages[0][2] is False
    assert desktop.gui_main(["--port", "bad"]) == 2
    assert messages[1][0] == "Cubby" and "参数无效" in messages[1][1] and messages[1][2] is True


def test_pythonw_relay_for_windows_desktop_entry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    spawned: list[tuple[list[str], dict[str, Any]]] = []

    class _FakePopen:
        def __init__(self, cmd: list[str], **kwargs: Any) -> None:
            spawned.append((cmd, kwargs))

    monkeypatch.setattr(desktop.subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(desktop.os, "name", "nt")
    exe = tmp_path / "python.exe"
    _ = exe.write_text("", encoding="utf-8")
    _ = (tmp_path / "pythonw.exe").write_text("", encoding="utf-8")
    monkeypatch.setattr(desktop.sys, "executable", str(exe))
    args = argparse.Namespace(home="/tmp/h", host="0.0.0.0", port=9000, file_port=9001)
    assert desktop.relay_desktop_to_pythonw(args) is True
    cmd, kwargs = spawned[0]
    assert cmd[:4] == [str(tmp_path / "pythonw.exe"), "-m", "cubby_library", "desktop"]
    assert cmd[4:] == ["--home", "/tmp/h", "--host", "0.0.0.0", "--port", "9000", "--file-port", "9001"]
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    monkeypatch.setattr(desktop.sys, "executable", str(tmp_path / "pythonw.exe"))
    assert desktop.relay_desktop_to_pythonw(args) is False
    monkeypatch.setattr(desktop.os, "name", "posix")
    monkeypatch.setattr(desktop.sys, "executable", str(exe))
    assert desktop.relay_desktop_to_pythonw(args) is False


def test_cli_desktop_prefers_pythonw_relay(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []
    monkeypatch.setattr(desktop, "relay_desktop_to_pythonw", lambda _args: True)
    monkeypatch.setattr(desktop, "run_desktop", lambda _args: called.append("run") or 0)
    assert cli.main(["desktop", "--port", "9000"]) == 0
    assert called == []
    monkeypatch.setattr(desktop, "relay_desktop_to_pythonw", lambda _args: False)
    assert cli.main(["desktop", "--port", "9000"]) == 0
    assert called == ["run"]


def test_ensure_standard_streams_fills_missing_pythonw_streams(monkeypatch: pytest.MonkeyPatch) -> None:
    kept = io.StringIO()
    monkeypatch.setattr(desktop.sys, "stdout", None)
    monkeypatch.setattr(desktop.sys, "stderr", kept)
    desktop._ensure_standard_streams()
    created = sys.stdout
    assert created is not None and created is not kept and sys.stderr is kept
    created.write("discard")
    created.close()


def test_run_desktop_reports_unexpected_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state, log = _patch_session(monkeypatch, tmp_path, wait_error=RuntimeError("意外中断"))
    assert desktop.run_desktop(state["args"]) == 1
    assert state["messages"] == [("Cubby", "启动失败：意外中断", True)]
    assert log[-3:] == ["stop:main", "stop:file", "context.close"]


def test_cli_desktop_dispatch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    received: list[argparse.Namespace] = []
    monkeypatch.setattr(desktop, "relay_desktop_to_pythonw", lambda _args: False)
    monkeypatch.setattr(desktop, "run_desktop", lambda args: (received.append(args), 0)[1])
    code = cli.main(
        [
            "desktop",
            "--home",
            str(tmp_path),
            "--host",
            "0.0.0.0",
            "--port",
            "9333",
            "--file-port",
            "9334",
        ]
    )
    assert code == 0 and len(received) == 1
    args = received[0]
    assert (args.home, args.host, args.port, args.file_port) == (str(tmp_path), "0.0.0.0", 9333, 9334)


def test_run_desktop_reports_home_resolution_error(monkeypatch: pytest.MonkeyPatch) -> None:
    messages: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(
        desktop, "show_message", lambda title, message, error=False: messages.append((title, message, error))
    )

    def _missing(raw: Any) -> Path:
        raise CubbyError("CONFIG_ERROR", "尚未设置 Cubby 数据目录", hint="先询问用户后执行 cubby home set <目录>")

    monkeypatch.setattr(desktop, "resolve_home", _missing)
    args = argparse.Namespace(home=None, host=None, port=None, file_port=None)
    assert desktop.run_desktop(args) == 1
    assert "启动失败" in messages[0][1] and "cubby home set" in messages[0][1]
    assert messages[0][2] is True


def test_launchers_directory_removed() -> None:
    assert not (ROOT / "launchers").exists()
