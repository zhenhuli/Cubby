"""桌面模式单元测试：浏览器发现、应用窗口参数、窗口探测、消息框与启停/模式切换生命周期。"""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.interfaces import cli, desktop
from cubby_library.interfaces.server_control import ServerControl

ROOT = Path(__file__).resolve().parents[2]


class _FakeProc:
    def __init__(self, log: list[str], *, terminate_error: bool = False) -> None:
        self.log = log
        self.terminated = False
        self.terminate_error = terminate_error

    def terminate(self) -> None:
        if self.terminate_error:
            raise OSError("already gone")
        self.terminated = True
        self.log.append("terminate")


class _FakeWatcher:
    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state

    def is_closed(self) -> bool:
        action = self.state.get("poll_action")
        if action is not None:
            action(self.state)
        return bool(self.state["closed"])


def _patch_desktop(  # noqa: C901 - 测试夹具按场景注入多个可选项
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    host: str = "127.0.0.1",
    commands: list[str | None] | None = None,
    start_error: BaseException | None = None,
    second_start_error: BaseException | None = None,
    launch_error: BaseException | None = None,
    watcher_error: BaseException | None = None,
    poll_action: Any = None,
    closed: bool = False,
) -> dict[str, Any]:
    home = tmp_path / "home"
    log: list[str] = []
    state: dict[str, Any] = {
        "home": home,
        "log": log,
        "messages": [],
        "launched": [],
        "sessions": [],
        "closed": closed,
        "poll_action": poll_action,
        "commands": list(commands or []),
        "proc": _FakeProc(log),
    }
    control = ServerControl()
    for command in state["commands"]:
        if command is None:
            control.request_stop()
        else:
            control.request_mode(command)
    state["control"] = control

    class _Session:
        def __init__(self, session_home: Path, config: Any, session_control: ServerControl) -> None:
            self.home = session_home
            self.config = config
            self.control = session_control
            self.stopped = False
            self.index = len(state["sessions"]) + 1
            state["sessions"].append(self)

        def start(self) -> None:
            log.append(f"session.start:{self.config.server.host}:{self.config.server.port}")
            if start_error is not None and self.index == 1:
                raise start_error
            if second_start_error is not None and self.index == 2:
                raise second_start_error

        def stop(self) -> None:
            if not self.stopped:
                self.stopped = True
                log.append(f"session.stop:{self.config.server.host}")

    def _launch(browser: Path, url: str, profile_dir: Path) -> _FakeProc:
        state["launched"].append({"browser": browser, "url": url, "profile_dir": profile_dir})
        log.append("launch")
        if launch_error is not None:
            raise launch_error
        return state["proc"]

    def _open_watcher(proc: Any, existing: set[int]) -> _FakeWatcher:
        state["watcher_args"] = {"proc": proc, "existing": set(existing)}
        log.append("watcher")
        if watcher_error is not None:
            raise watcher_error
        return _FakeWatcher(state)

    monkeypatch.setattr(desktop, "ServiceSession", _Session)
    monkeypatch.setattr(desktop, "ServerControl", lambda: control)
    monkeypatch.setattr(desktop, "is_cubby_running", lambda port: False)
    monkeypatch.setattr(desktop, "find_browser", lambda: Path("/browser"))
    monkeypatch.setattr(desktop, "snapshot_windows", lambda: {7, 8})
    monkeypatch.setattr(desktop, "launch_browser", _launch)
    monkeypatch.setattr(desktop, "open_browser_watcher", _open_watcher)
    monkeypatch.setattr(
        desktop, "show_message", lambda title, message, error=False: state["messages"].append((title, message, error))
    )
    state["args"] = argparse.Namespace(home=str(home), host=host, port=9123, file_port=9124)
    return state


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


def test_run_desktop_opens_window_and_stops_on_close(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_desktop(monkeypatch, tmp_path, closed=True)
    assert desktop.run_desktop(state["args"]) == 0
    home = state["home"]
    assert state["launched"] == [
        {"browser": Path("/browser"), "url": "http://127.0.0.1:9123/", "profile_dir": home / "data" / "desktop-profile"}
    ]
    assert state["log"] == ["session.start:127.0.0.1:9123", "launch", "watcher", "session.stop:127.0.0.1"]
    assert state["watcher_args"] == {"proc": state["proc"], "existing": {7, 8}}
    assert state["sessions"][0].stopped is True


def test_run_desktop_lan_host_still_opens_loopback_window(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_desktop(monkeypatch, tmp_path, host="0.0.0.0", closed=True)
    assert desktop.run_desktop(state["args"]) == 0
    assert state["launched"][0]["url"] == "http://127.0.0.1:9123/"
    assert state["log"][0] == "session.start:0.0.0.0:9123"


def test_run_desktop_stop_command_terminates_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_desktop(monkeypatch, tmp_path, commands=[None])
    assert desktop.run_desktop(state["args"]) == 0
    assert state["proc"].terminated is True
    assert state["log"] == ["session.start:127.0.0.1:9123", "launch", "watcher", "terminate", "session.stop:127.0.0.1"]


def test_run_desktop_mode_command_restarts_session_in_place(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_desktop(monkeypatch, tmp_path, commands=["lan", None])
    assert desktop.run_desktop(state["args"]) == 0
    hosts = [session.config.server.host for session in state["sessions"]]
    assert hosts == ["127.0.0.1", "0.0.0.0"]
    assert len(state["launched"]) == 1
    assert state["log"] == [
        "session.start:127.0.0.1:9123",
        "launch",
        "watcher",
        "session.stop:127.0.0.1",
        "session.start:0.0.0.0:9123",
        "terminate",
        "session.stop:0.0.0.0",
    ]


def test_run_desktop_same_mode_command_keeps_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_desktop(monkeypatch, tmp_path, commands=["local", None])
    assert desktop.run_desktop(state["args"]) == 0
    assert len(state["sessions"]) == 1
    assert state["sessions"][0].config.server.host == "127.0.0.1"


def test_run_desktop_mode_restart_failure_is_reported(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_desktop(
        monkeypatch,
        tmp_path,
        commands=["lan"],
        second_start_error=CubbyError("RUNTIME_UNAVAILABLE", "主服务启动失败", hint="检查主端口"),
    )
    assert desktop.run_desktop(state["args"]) == 1
    assert state["messages"] == [("Cubby", "启动失败：主服务启动失败（检查主端口）", True)]
    assert state["sessions"][0].stopped is True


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


def test_window_handle_watcher_tracks_is_window(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeUser32:
        def __init__(self) -> None:
            self.calls = 0

        def IsWindow(self, hwnd: int) -> bool:
            assert hwnd == 55
            self.calls += 1
            return self.calls < 3

    fake_user32 = _FakeUser32()
    monkeypatch.setattr(desktop, "_user32", lambda: fake_user32)
    watcher = desktop._WindowHandleWatcher(55)
    assert watcher.is_closed() is False
    assert watcher.is_closed() is False
    assert watcher.is_closed() is True


def test_process_watcher_and_open_browser_watcher_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Proc:
        def __init__(self, codes: list[int | None]) -> None:
            self.codes = codes

        def poll(self) -> int | None:
            if len(self.codes) > 1:
                return self.codes.pop(0)
            return self.codes[0]

    proc = _Proc([None, 0])
    watcher = desktop.open_browser_watcher(proc, {9}, platform_name="posix")
    assert isinstance(watcher, desktop._ProcessWatcher)
    assert watcher.is_closed() is False
    assert watcher.is_closed() is True

    monkeypatch.setattr(desktop, "_wait_new_window", lambda title, existing, timeout: 55)
    nt_watcher = desktop.open_browser_watcher(proc, {9}, platform_name="nt")
    assert isinstance(nt_watcher, desktop._WindowHandleWatcher)
    monkeypatch.setattr(desktop, "_wait_new_window", lambda title, existing, timeout: None)
    with pytest.raises(OSError, match="桌面窗口未能打开"):
        desktop.open_browser_watcher(proc, set(), platform_name="nt")


def test_snapshot_windows_collects_handles(monkeypatch: pytest.MonkeyPatch) -> None:
    if os.name != "nt":
        assert desktop.snapshot_windows() == set()
        return
    monkeypatch.setattr(desktop, "_enum_visible_windows", lambda visit: [visit(1), visit(2)])
    assert desktop.snapshot_windows() == {1, 2}


def test_run_desktop_already_running(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    messages: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(desktop, "is_cubby_running", lambda port: True)
    monkeypatch.setattr(
        desktop, "show_message", lambda title, message, error=False: messages.append((title, message, error))
    )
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
    state = _patch_desktop(
        monkeypatch, tmp_path, start_error=CubbyError("STORAGE_ERROR", "数据库损坏", hint="恢复备份")
    )
    assert desktop.run_desktop(state["args"]) == 1
    assert state["messages"] == [("Cubby", "启动失败：数据库损坏（恢复备份）", True)]
    assert state["sessions"][0].stopped is True


def test_run_desktop_cleans_up_when_launch_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_desktop(monkeypatch, tmp_path, launch_error=OSError("浏览器无法启动"))
    assert desktop.run_desktop(state["args"]) == 1
    assert state["sessions"][0].stopped is True
    assert state["log"][-2:] == ["launch", "session.stop:127.0.0.1"]
    assert state["messages"][0][1] == "启动桌面窗口失败：浏览器无法启动"


def test_run_desktop_cleans_up_when_window_watcher_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    state = _patch_desktop(monkeypatch, tmp_path, watcher_error=OSError("桌面窗口未能打开"))
    assert desktop.run_desktop(state["args"]) == 1
    assert state["sessions"][0].stopped is True
    assert state["messages"][0][1] == "启动桌面窗口失败：桌面窗口未能打开"


def test_run_desktop_keyboard_interrupt_terminates_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def _interrupt(state: dict[str, Any]) -> None:
        raise KeyboardInterrupt

    state = _patch_desktop(monkeypatch, tmp_path, poll_action=_interrupt)
    assert desktop.run_desktop(state["args"]) == 130
    assert state["proc"].terminated is True
    assert state["log"][-2:] == ["session.stop:127.0.0.1", "terminate"]


def test_run_desktop_reports_unexpected_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def _boom(state: dict[str, Any]) -> None:
        raise RuntimeError("意外中断")

    state = _patch_desktop(monkeypatch, tmp_path, poll_action=_boom)
    assert desktop.run_desktop(state["args"]) == 1
    assert state["messages"] == [("Cubby", "启动失败：意外中断", True)]
    assert state["sessions"][0].stopped is True


def test_terminate_browser_ignores_none_and_errors() -> None:
    desktop._terminate_browser(None)
    proc = _FakeProc([], terminate_error=True)
    desktop._terminate_browser(proc)  # type: ignore[arg-type]
    assert proc.terminated is False


def test_ensure_standard_streams_fills_missing_pythonw_streams(monkeypatch: pytest.MonkeyPatch) -> None:
    kept = io.StringIO()
    monkeypatch.setattr(desktop.sys, "stdout", None)
    monkeypatch.setattr(desktop.sys, "stderr", kept)
    desktop._ensure_standard_streams()
    created = sys.stdout
    assert created is not None and created is not kept and sys.stderr is kept
    created.write("discard")
    created.close()


def test_cli_desktop_dispatch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    received: list[argparse.Namespace] = []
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


def test_desktop_launchers_exist_and_hide_console() -> None:
    vbs = (ROOT / "launchers" / "Cubby.vbs").read_text(encoding="utf-8")
    ps1_raw = (ROOT / "launchers" / "desktop-launcher.ps1").read_bytes()
    assert ps1_raw.startswith(b"\xef\xbb\xbf")
    ps1 = ps1_raw.decode("utf-8-sig")
    plist = (ROOT / "launchers" / "Cubby.app" / "Contents" / "Info.plist").read_text(encoding="utf-8")
    mac_bin = (ROOT / "launchers" / "Cubby.app" / "Contents" / "MacOS" / "Cubby").read_text(encoding="utf-8")
    assert "desktop-launcher.ps1" in vbs and "shell.Run cmd, 0, False" in vbs
    assert "python.exe" in ps1 and "pythonw.exe" in ps1 and "Python 3.11" in ps1
    assert "'cubby_library', 'desktop'" in ps1
    assert "<string>Cubby</string>" in plist and "CFBundleExecutable" in plist
    assert mac_bin.startswith("#!/bin/bash")
    assert "python3 -m cubby_library desktop" in mac_bin and "Python 3.11" in mac_bin
