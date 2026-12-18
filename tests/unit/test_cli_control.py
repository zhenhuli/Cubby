"""Agent 启停命令（status/start/stop/restart/mode）与 HTTP 请求辅助的单元测试。"""

from __future__ import annotations

import argparse
import io
import json
import os
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.interfaces import cli_control
from cubby_library.interfaces.instance import InstanceRecord, write_instance


def _status(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "running": False,
        "mode": "local",
        "host": "127.0.0.1",
        "port": 8765,
        "file_port": 8766,
        "local_url": "http://127.0.0.1:8765/",
        "lan_urls": [],
        "mcp_local_url": "http://127.0.0.1:8765/mcp",
        "pid": None,
        "started_at": None,
        "home": "/tmp/home",
    }
    payload.update(overrides)
    return payload


class _Proc:
    def __init__(self, code: int | None = None) -> None:
        self.code = code

    def poll(self) -> int | None:
        return self.code


def test_collect_status_running_lan_and_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    record = InstanceRecord(
        pid=4321,
        host="0.0.0.0",
        port=8765,
        file_port=8766,
        mode="lan",
        started_at="2026-12-18T10:00:00+08:00",
    )
    write_instance(home, record)
    monkeypatch.setattr(cli_control, "probe_health", lambda port: True)
    monkeypatch.setattr(cli_control, "lan_ipv4_addresses", lambda: ["192.168.1.8"])
    running = cli_control.collect_status(home)
    assert running["running"] is True
    assert running["mode"] == "lan"
    assert running["lan_urls"] == ["http://192.168.1.8:8765/"]
    assert running["pid"] == 4321
    assert running["home"] == str(home)

    monkeypatch.setattr(cli_control, "probe_health", lambda port: False)
    stopped = cli_control.collect_status(home)
    assert stopped["running"] is False
    assert stopped["pid"] is None
    assert stopped["lan_urls"] == []
    assert stopped["mode"] == "local"


def test_run_status_human_and_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    running = _status(running=True, pid=99, home=str(tmp_path))
    monkeypatch.setattr(cli_control, "collect_status", lambda home: running)
    args = argparse.Namespace(home=str(tmp_path), json=False)
    assert cli_control.run_status(args) == 0
    out = capsys.readouterr().out
    assert "运行中" in out and "PID：99" in out and "仅本机" in out
    args.json = True
    assert cli_control.run_status(args) == 0
    assert json.loads(capsys.readouterr().out)["port"] == 8765

    stopped = _status(running=False, home=str(tmp_path))
    monkeypatch.setattr(cli_control, "collect_status", lambda home: stopped)
    args.json = False
    assert cli_control.run_status(args) == 0
    out = capsys.readouterr().out
    assert "未运行" in out and "仅本机" in out


def test_run_start_already_running_same_mode_and_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli_control, "spawn_desktop", lambda *a, **k: pytest.fail("不应启动新进程"))
    running = _status(running=True, mode="local")
    monkeypatch.setattr(cli_control, "collect_status", lambda home: running)
    args = argparse.Namespace(home=str(tmp_path), mode=None, port=None, file_port=None, timeout=1.0, json=True)
    assert cli_control.run_start(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["already_running"] is True and "switched_mode" not in payload

    calls: list[tuple[int, str]] = []
    monkeypatch.setattr(cli_control, "_post_mode", lambda port, mode: calls.append((port, mode)) or {})
    statuses = iter([_status(running=True, mode="local"), _status(running=True, mode="lan", host="0.0.0.0")])
    monkeypatch.setattr(cli_control, "collect_status", lambda home: next(statuses))
    args.mode = "lan"
    args.json = False
    assert cli_control.run_start(args) == 0
    out = capsys.readouterr().out
    assert calls == [(8765, "lan")] and "已在运行" in out and "局域网" in out


def test_run_start_spawns_desktop_and_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spawned: list[dict[str, Any]] = []

    def _spawn(home: Path, *, port: int | None = None, file_port: int | None = None) -> _Proc:
        spawned.append({"home": home, "port": port, "file_port": file_port})
        return _Proc(None)

    statuses = iter([_status(running=False), _status(running=True, mode="lan", host="0.0.0.0")])
    monkeypatch.setattr(cli_control, "spawn_desktop", _spawn)
    monkeypatch.setattr(cli_control, "collect_status", lambda home: next(statuses))
    monkeypatch.setattr(cli_control, "lan_ipv4_addresses", lambda: ["192.168.1.8"])
    args = argparse.Namespace(home=str(tmp_path), mode="lan", port=9000, file_port=9001, timeout=2.0, json=True)
    assert cli_control.run_start(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["already_running"] is False and payload["mode"] == "lan"
    assert spawned == [{"home": tmp_path, "port": 9000, "file_port": 9001}]
    raw = json.loads((tmp_path / "config" / "cubby.json").read_text(encoding="utf-8"))
    assert raw == {"server": {"host": "0.0.0.0"}}

    statuses = iter([_status(running=False), _status(running=True)])
    args.json = False
    args.mode = "local"
    assert cli_control.run_start(args) == 0
    out = capsys.readouterr().out
    assert "已启动" in out and "关闭 WebUI 窗口即停止服务" in out


def test_run_start_timeout_and_early_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_control, "collect_status", lambda home: _status(running=False))
    monkeypatch.setattr(cli_control, "spawn_desktop", lambda *a, **k: _Proc(None))
    args = argparse.Namespace(home=str(tmp_path), mode=None, port=None, file_port=None, timeout=0.05, json=False)
    with pytest.raises(CubbyError) as excinfo:
        cli_control.run_start(args)
    assert excinfo.value.message == "服务启动超时"

    monkeypatch.setattr(cli_control, "spawn_desktop", lambda *a, **k: _Proc(1))
    args.timeout = 1.0
    with pytest.raises(CubbyError) as excinfo:
        cli_control.run_start(args)
    assert excinfo.value.message == "服务启动失败"


def test_spawn_desktop_builds_detached_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[tuple[list[str], dict[str, Any]]] = []

    class _FakePopen:
        def __init__(self, cmd: list[str], **kwargs: Any) -> None:
            captured.append((cmd, kwargs))

    monkeypatch.setattr(cli_control.subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(cli_control, "_background_python", lambda: "/venv/pythonw")
    cli_control.spawn_desktop(tmp_path, port=9000, file_port=9001)
    cmd, kwargs = captured[0]
    assert cmd == [
        "/venv/pythonw",
        "-m",
        "cubby_library",
        "desktop",
        "--home",
        str(tmp_path),
        "--port",
        "9000",
        "--file-port",
        "9001",
    ]
    assert kwargs["stdin"] is cli_control.subprocess.DEVNULL
    assert kwargs["cwd"] == str(tmp_path)
    if os.name == "nt":
        assert kwargs["creationflags"] & getattr(cli_control.subprocess, "DETACHED_PROCESS", 0)
    else:
        assert kwargs["start_new_session"] is True


def test_background_python_prefers_pythonw_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = tmp_path / "python.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(cli_control.sys, "executable", str(exe))
    expected = str(exe)
    if os.name == "nt" and exe.with_name("pythonw.exe").exists():
        expected = str(exe.with_name("pythonw.exe"))
    assert cli_control._background_python() == expected
    if os.name == "nt":
        exe.with_name("pythonw.exe").write_text("", encoding="utf-8")
        assert cli_control._background_python() == str(exe.with_name("pythonw.exe"))


def test_run_stop_not_running_and_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli_control, "collect_status", lambda home: _status(running=False))
    args = argparse.Namespace(home=str(tmp_path), timeout=1.0, json=True)
    assert cli_control.run_stop(args) == 0
    assert json.loads(capsys.readouterr().out) == {"stopped": False, "running": False, "home": str(tmp_path)}

    posted: list[int] = []
    monkeypatch.setattr(cli_control, "collect_status", lambda home: _status(running=True))
    monkeypatch.setattr(cli_control, "_post_shutdown", lambda port: posted.append(port) or {"ok": True})
    monkeypatch.setattr(cli_control, "probe_health", lambda port: False)
    args.json = False
    assert cli_control.run_stop(args) == 0
    assert posted == [8765] and "已停止" in capsys.readouterr().out


def test_run_stop_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_control, "collect_status", lambda home: _status(running=True))
    monkeypatch.setattr(cli_control, "_post_shutdown", lambda port: {"ok": True})
    monkeypatch.setattr(cli_control, "probe_health", lambda port: True)
    args = argparse.Namespace(home=str(tmp_path), timeout=0.05, json=False)
    with pytest.raises(CubbyError) as excinfo:
        cli_control.run_stop(args)
    assert excinfo.value.message == "停止服务超时"


def test_run_mode_offline_writes_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    statuses = iter([_status(running=False), _status(running=False, mode="lan", host="0.0.0.0")])
    monkeypatch.setattr(cli_control, "collect_status", lambda home: next(statuses))
    args = argparse.Namespace(home=str(tmp_path), target_mode="lan", timeout=1.0, json=True)
    assert cli_control.run_mode(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["changed"] is True and payload["restarted"] is False and payload["mode"] == "lan"
    raw = json.loads((tmp_path / "config" / "cubby.json").read_text(encoding="utf-8"))
    assert raw == {"server": {"host": "0.0.0.0"}}


def test_run_mode_running_switches_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[int, str]] = []
    monkeypatch.setattr(cli_control, "_post_mode", lambda port, mode: calls.append((port, mode)) or {})
    lan_running = _status(running=True, mode="lan", host="0.0.0.0", lan_urls=["http://192.168.1.8:8765/"])
    statuses = iter([_status(running=True, mode="local"), lan_running, lan_running])
    monkeypatch.setattr(cli_control, "collect_status", lambda home: next(statuses))
    args = argparse.Namespace(home=str(tmp_path), target_mode="lan", timeout=1.0, json=False)
    assert cli_control.run_mode(args) == 0
    out = capsys.readouterr().out
    assert calls == [(8765, "lan")] and "已切换" in out and "192.168.1.8" in out
    args.target_mode = "lan"
    assert cli_control.run_mode(args) == 0
    assert "无需切换" in capsys.readouterr().out
    assert calls[-1] == (8765, "lan")


def test_wait_mode_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_control, "collect_status", lambda home: _status(running=False))
    with pytest.raises(CubbyError) as excinfo:
        cli_control._wait_mode(tmp_path, "lan", timeout=0.05)
    assert excinfo.value.message == "等待模式切换生效超时"


def test_run_restart_stops_then_starts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    monkeypatch.setattr(cli_control, "collect_status", lambda home: _status(running=True))
    monkeypatch.setattr(cli_control, "_post_shutdown", lambda port: events.append(f"stop:{port}") or {})
    monkeypatch.setattr(cli_control, "_wait_stopped", lambda port, timeout: events.append("wait"))
    monkeypatch.setattr(
        cli_control,
        "run_start",
        lambda args: events.append(f"start:{args.mode}:{args.port}:{args.json}") or 0,
    )
    args = argparse.Namespace(home=str(tmp_path), mode="lan", port=9000, file_port=None, timeout=2.0, json=True)
    assert cli_control.run_restart(args) == 0
    assert events == ["stop:8765", "wait", "start:lan:9000:True"]


def test_run_restart_when_not_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    monkeypatch.setattr(cli_control, "collect_status", lambda home: _status(running=False))
    monkeypatch.setattr(cli_control, "_post_shutdown", lambda port: pytest.fail("不应停止"))
    monkeypatch.setattr(cli_control, "run_start", lambda args: events.append("start") or 0)
    args = argparse.Namespace(home=str(tmp_path), mode=None, port=None, file_port=None, timeout=2.0, json=False)
    assert cli_control.run_restart(args) == 0
    assert events == ["start"]


class _Response:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def test_request_json_success_and_error_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[Any] = []

    def _ok(request: Any, timeout: float) -> _Response:
        captured.append(request)
        return _Response(b'{"ok": true}')

    monkeypatch.setattr(cli_control.urllib.request, "urlopen", _ok)
    assert cli_control._request_json("POST", "http://127.0.0.1:8765/api/server/mode", {"mode": "lan"}) == {"ok": True}
    assert captured[0].method == "POST"
    assert json.loads(captured[0].data.decode("utf-8")) == {"mode": "lan"}
    assert cli_control._request_json("GET", "http://127.0.0.1:8765/api/server/status") == {"ok": True}

    error_body = {"error": {"code": "FORBIDDEN", "message": "仅主机主人可执行此操作", "hint": "本机访问"}}
    body = io.BytesIO(json.dumps(error_body).encode())

    def _http_error(request: Any, timeout: float) -> Any:
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, body)

    monkeypatch.setattr(cli_control.urllib.request, "urlopen", _http_error)
    with pytest.raises(CubbyError) as excinfo:
        cli_control._request_json("POST", "http://127.0.0.1:8765/api/server/mode", {"mode": "lan"})
    assert excinfo.value.code == "FORBIDDEN" and excinfo.value.message == "仅主机主人可执行此操作"

    def _http_error_plain(request: Any, timeout: float) -> Any:
        raise urllib.error.HTTPError(request.full_url, 500, "Server Error", {}, io.BytesIO(b"oops"))

    monkeypatch.setattr(cli_control.urllib.request, "urlopen", _http_error_plain)
    with pytest.raises(CubbyError) as excinfo:
        cli_control._request_json("GET", "http://127.0.0.1:8765/api/server/status")
    assert excinfo.value.message == "请求失败（HTTP 500）"

    def _network_error(request: Any, timeout: float) -> Any:
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(cli_control.urllib.request, "urlopen", _network_error)
    with pytest.raises(CubbyError) as excinfo:
        cli_control._request_json("GET", "http://127.0.0.1:8765/api/server/status")
    assert excinfo.value.message == "无法连接 Cubby 服务"

    monkeypatch.setattr(cli_control.urllib.request, "urlopen", lambda request, timeout: _Response(b"not json"))
    with pytest.raises(CubbyError) as excinfo:
        cli_control._request_json("GET", "http://127.0.0.1:8765/api/server/status")
    assert excinfo.value.message == "服务返回了无法解析的响应"

    monkeypatch.setattr(cli_control.urllib.request, "urlopen", lambda request, timeout: _Response(b"[1, 2]"))
    assert cli_control._request_json("GET", "http://127.0.0.1:8765/api/server/status") == {}
