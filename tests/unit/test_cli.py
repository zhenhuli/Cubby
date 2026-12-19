from __future__ import annotations

import importlib
import json
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest

from cubby_library.interfaces import cli
from cubby_library.interfaces.file_channel import FileChannelState
from cubby_library.interfaces.rest.deps import RestState


@pytest.fixture(autouse=True)
def _clear_cubby_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CUBBY_ENV", raising=False)


class _FakeHandle:
    def __init__(self) -> None:
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


class _FakeServer:
    """模拟 uvicorn.Server，用于覆盖 start_file_server 的启动成功与失败路径。"""

    def __init__(self, config: Any, *, started: bool = True) -> None:
        self.config = config
        self.started = False
        self.should_exit = False
        self._started_target = started

    def run(self) -> None:
        self.started = self._started_target


def test_serve_starts_main_and_file_servers(monkeypatch, tmp_path: Path) -> None:
    main_calls: list[tuple[object, str, int]] = []
    file_calls: list[tuple[object, str, int]] = []
    handles = {"main": _FakeHandle(), "file": _FakeHandle()}

    def fake_main(app: Any, host: str, port: int) -> _FakeHandle:
        main_calls.append((app, host, port))
        assert isinstance(app.state.cubby, RestState)
        return handles["main"]

    def fake_start(app: Any, host: str, port: int) -> _FakeHandle:
        file_calls.append((app, host, port))
        assert isinstance(app.state.cubby, FileChannelState)
        return handles["file"]

    monkeypatch.setattr(cli, "start_main_server", fake_main)
    monkeypatch.setattr(cli, "start_file_server", fake_start)
    monkeypatch.setattr(cli, "_wait_until_interrupted", lambda: None)
    code = cli.main(
        [
            "serve",
            "--home",
            str(tmp_path / "home"),
            "--host",
            "0.0.0.0",
            "--port",
            "9999",
            "--file-port",
            "9998",
            "--no-browser",
        ]
    )
    assert code == 0
    assert len(main_calls) == 1
    assert len(file_calls) == 1
    app, host, port = main_calls[0]
    assert app is not None
    assert (host, port) == ("0.0.0.0", 9999)
    file_app, file_host, file_port = file_calls[0]
    assert file_app is not None
    assert (file_host, file_port) == ("0.0.0.0", 9998)
    assert handles["main"].stopped is True and handles["file"].stopped is True
    home = tmp_path / "home"
    for name in ("data", "config", "logs", "models"):
        assert (home / name).is_dir()
    assert (home / "config" / "session-secret.txt").is_file()


def test_serve_reads_config_and_env(monkeypatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    (home / "config" / "cubby.json").write_text(
        json.dumps({"server": {"host": "127.0.0.2", "port": 9100, "file_port": 9101, "open_browser": False}}),
        encoding="utf-8",
    )
    captured: list[tuple[str, int]] = []

    def fake_main(app: Any, host: str, port: int) -> _FakeHandle:
        captured.append((host, port))
        return _FakeHandle()

    monkeypatch.setattr(cli, "start_main_server", fake_main)
    monkeypatch.setattr(cli, "start_file_server", lambda app, host, port: _FakeHandle())
    monkeypatch.setattr(cli, "_wait_until_interrupted", lambda: None)
    monkeypatch.setattr(cli, "resolve_home", lambda _explicit: home)
    monkeypatch.setenv("CUBBY_PORT", "9200")
    code = cli.main(["serve"])
    assert code == 0
    assert captured == [("127.0.0.2", 9200)]


def test_serve_dev_environment_uses_dev_default_ports(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    captured: dict[str, tuple[str, int]] = {}
    monkeypatch.setattr(cli, "resolve_home", lambda _explicit: tmp_path / "home")
    monkeypatch.setattr(cli, "_wait_until_interrupted", lambda: None)
    monkeypatch.setattr(
        cli,
        "start_main_server",
        lambda app, host, port: (captured.__setitem__("main", (host, port)), _FakeHandle())[1],
    )
    monkeypatch.setattr(
        cli,
        "start_file_server",
        lambda app, host, port: (captured.__setitem__("file", (host, port)), _FakeHandle())[1],
    )
    monkeypatch.setenv("CUBBY_ENV", "dev")
    assert cli.main(["serve", "--no-browser"]) == 0
    assert captured == {"main": ("127.0.0.1", 8865), "file": ("127.0.0.1", 8866)}


def test_serve_cli_overrides_config_and_env(monkeypatch, tmp_path: Path) -> None:
    main_calls: list[tuple[str, int]] = []
    file_calls: list[tuple[str, int]] = []
    monkeypatch.setattr(cli, "_wait_until_interrupted", lambda: None)
    monkeypatch.setattr(
        cli,
        "start_main_server",
        lambda app, host, port: (main_calls.append((host, port)), _FakeHandle())[1],
    )
    monkeypatch.setattr(
        cli,
        "start_file_server",
        lambda app, host, port: (file_calls.append((host, port)), _FakeHandle())[1],
    )
    monkeypatch.setenv("CUBBY_PORT", "9200")
    monkeypatch.setenv("CUBBY_HOST", "127.0.0.9")
    code = cli.main(
        ["serve", "--home", str(tmp_path / "home"), "--host", "127.0.0.8", "--port", "9300", "--file-port", "9301"]
    )
    assert code == 0
    assert main_calls == [("127.0.0.8", 9300)]
    assert file_calls == [("127.0.0.8", 9301)]


def test_no_browser_flag_disables_open_browser(tmp_path: Path) -> None:
    from cubby_library.config import load_config

    parser = cli.build_parser()
    args = parser.parse_args(["serve", "--home", str(tmp_path), "--no-browser"])
    assert args.no_browser is True
    config = load_config(tmp_path, env={})
    effective = cli.apply_cli_overrides(config, args)
    assert effective.server.open_browser is False
    args_default = parser.parse_args(["serve", "--home", str(tmp_path)])
    default_effective = cli.apply_cli_overrides(load_config(tmp_path, env={}), args_default)
    assert default_effective.server.open_browser is True


def test_serve_rejects_invalid_ports(monkeypatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(cli, "start_main_server", lambda app, host, port: _FakeHandle())
    monkeypatch.setattr(cli, "start_file_server", lambda app, host, port: _FakeHandle())
    assert cli.main(["serve", "--home", str(tmp_path / "home"), "--port", "9300", "--file-port", "9300"]) == 1
    assert "不能相同" in capsys.readouterr().err
    assert cli.main(["serve", "--home", str(tmp_path / "home"), "--port", "0"]) == 1
    assert "1–65535" in capsys.readouterr().err


def test_serve_startup_failure_returns_error(monkeypatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def broken_start(app: Any, host: str, port: int) -> _FakeHandle:
        raise cli.CubbyError("RUNTIME_UNAVAILABLE", "文件通道启动失败", hint="检查端口")

    monkeypatch.setattr(cli, "start_file_server", broken_start)
    assert cli.main(["serve", "--home", str(tmp_path / "home")]) == 1
    err = capsys.readouterr().err
    assert "启动失败" in err and "检查端口" in err


def test_start_file_server_success_and_failure(monkeypatch, tmp_path: Path) -> None:
    created: list[_FakeServer] = []

    def fake_server(config: Any) -> _FakeServer:
        server = _FakeServer(config)
        created.append(server)
        return server

    monkeypatch.setattr(cli.uvicorn, "Server", fake_server)
    app = cli.create_app(tmp_path / "home")
    handle = cli.start_file_server(app, "127.0.0.1", 9998)
    assert created[0].config.port == 9998
    assert created[0].config.access_log is False
    assert created[0].started is True
    handle.stop()
    assert created[0].should_exit is True

    monkeypatch.setattr(cli.uvicorn, "Server", lambda config: _FakeServer(config, started=False))
    with pytest.raises(cli.CubbyError) as excinfo:
        cli.start_file_server(app, "127.0.0.1", 9998)
    assert excinfo.value.code == "RUNTIME_UNAVAILABLE"


def test_print_startup_variants(capsys: pytest.CaptureFixture[str]) -> None:
    cli._print_startup("127.0.0.1", 8765, 8766)
    out = capsys.readouterr().out
    assert "8765" in out and "8766" in out
    cli._print_startup("0.0.0.0", 8765, 8766)
    out = capsys.readouterr().out
    assert "127.0.0.1" in out and "局域网" in out
    cli._print_startup("0.0.0.0", 8765, 8766, public_host="https://cubby.example.com")
    out = capsys.readouterr().out
    assert "公开访问：https://cubby.example.com/" in out and "http://https" not in out
    cli._print_startup("::1", 8765, 8766)
    out = capsys.readouterr().out
    assert "主服务：http://[::1]:8765/" in out and "文件通道：http://[::1]:8766" in out


def test_serve_entry_flow(monkeypatch, tmp_path: Path) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        cli,
        "start_main_server",
        lambda app, host, port: (calls.append("main"), _FakeHandle())[1],
    )
    monkeypatch.setattr(cli, "start_file_server", lambda app, host, port: (calls.append("file"), _FakeHandle())[1])
    monkeypatch.setattr(cli, "_wait_until_interrupted", lambda: calls.append("wait"))
    args = cli.build_parser().parse_args(["serve", "--home", str(tmp_path / "entry")])
    assert cli.run_serve(args) == 0
    assert calls == ["file", "main", "wait"]


def test_missing_command_exits() -> None:
    with pytest.raises(SystemExit):
        cli.main([])


def test_module_entrypoint(monkeypatch, tmp_path: Path) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        cli,
        "start_main_server",
        lambda app, host, port: (calls.append("main"), _FakeHandle())[1],
    )
    monkeypatch.setattr(cli, "start_file_server", lambda app, host, port: (calls.append("file"), _FakeHandle())[1])
    monkeypatch.setattr(cli, "_wait_until_interrupted", lambda: None)
    monkeypatch.setattr(sys, "argv", ["cubby", "serve", "--home", str(tmp_path / "entry-home")])
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("cubby_library", run_name="__main__")
    assert exc.value.code == 0
    assert calls == ["file", "main"]
    assert (tmp_path / "entry-home" / "logs").is_dir()


def test_module_import_does_not_start_server() -> None:
    module = importlib.import_module("cubby_library.__main__")
    assert module.main is cli.main
