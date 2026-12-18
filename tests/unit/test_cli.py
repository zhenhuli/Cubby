from __future__ import annotations

import importlib
import json
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest

from cubby_library.config import load_config
from cubby_library.errors import CubbyError
from cubby_library.interfaces import cli, cli_control


def _capture_foreground(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    captured: dict[str, Any] = {"calls": []}

    def _fake_run_foreground(home: Path, config: Any, *, on_ready: Any = None) -> int:
        captured["calls"].append({"home": home, "config": config, "on_ready": on_ready})
        if on_ready is not None:
            on_ready(config)
        return 0

    monkeypatch.setattr(cli, "run_foreground", _fake_run_foreground)
    return captured


def test_serve_starts_foreground_with_overrides(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    captured = _capture_foreground(monkeypatch)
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
    assert len(captured["calls"]) == 1
    call = captured["calls"][0]
    config = call["config"]
    assert (config.server.host, config.server.port, config.server.file_port) == ("0.0.0.0", 9999, 9998)
    assert config.server.open_browser is False
    home = tmp_path / "home"
    for name in ("data", "config", "logs", "models"):
        assert (home / name).is_dir()


def test_serve_reads_config_and_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    (home / "config" / "cubby.json").write_text(
        json.dumps({"server": {"host": "127.0.0.2", "port": 9100, "file_port": 9101, "open_browser": False}}),
        encoding="utf-8",
    )
    captured = _capture_foreground(monkeypatch)
    monkeypatch.setattr(cli, "resolve_home", lambda _explicit: home)
    monkeypatch.setenv("CUBBY_PORT", "9200")
    assert cli.main(["serve"]) == 0
    config = captured["calls"][0]["config"]
    assert (config.server.host, config.server.port) == ("127.0.0.2", 9200)


def test_serve_cli_overrides_config_and_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    captured = _capture_foreground(monkeypatch)
    monkeypatch.setenv("CUBBY_PORT", "9200")
    monkeypatch.setenv("CUBBY_HOST", "127.0.0.9")
    code = cli.main(
        ["serve", "--home", str(tmp_path / "home"), "--host", "127.0.0.8", "--port", "9300", "--file-port", "9301"]
    )
    assert code == 0
    config = captured["calls"][0]["config"]
    assert (config.server.host, config.server.port, config.server.file_port) == ("127.0.0.8", 9300, 9301)


def test_no_browser_flag_disables_open_browser(tmp_path: Path) -> None:
    parser = cli.build_parser()
    args = parser.parse_args(["serve", "--home", str(tmp_path), "--no-browser"])
    assert args.no_browser is True
    config = load_config(tmp_path, env={})
    effective = cli.apply_cli_overrides(config, args)
    assert effective.server.open_browser is False
    args_default = parser.parse_args(["serve", "--home", str(tmp_path)])
    default_effective = cli.apply_cli_overrides(load_config(tmp_path, env={}), args_default)
    assert default_effective.server.open_browser is True


def test_serve_rejects_invalid_ports(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "run_foreground", lambda *args, **kwargs: pytest.fail("不应启动服务"))
    assert cli.main(["serve", "--home", str(tmp_path / "home"), "--port", "9300", "--file-port", "9300"]) == 1
    assert "不能相同" in capsys.readouterr().err
    assert cli.main(["serve", "--home", str(tmp_path / "home"), "--port", "0"]) == 1
    assert "1–65535" in capsys.readouterr().err


def test_serve_startup_failure_returns_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def _broken(*args: Any, **kwargs: Any) -> int:
        raise CubbyError("RUNTIME_UNAVAILABLE", "文件通道启动失败", hint="检查端口")

    monkeypatch.setattr(cli, "run_foreground", _broken)
    assert cli.main(["serve", "--home", str(tmp_path / "home")]) == 1
    err = capsys.readouterr().err
    assert "启动失败" in err and "检查端口" in err


def test_serve_on_ready_prints_each_time_and_opens_browser_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(cli, "_maybe_open_browser", lambda cfg: opened.append(cfg.server.host))

    def _two_ready(home: Path, config: Any, *, on_ready: Any = None) -> int:
        assert on_ready is not None
        on_ready(config)
        on_ready(config)
        return 0

    monkeypatch.setattr(cli, "run_foreground", _two_ready)
    assert cli.main(["serve", "--home", str(tmp_path / "home"), "--no-browser"]) == 0
    out = capsys.readouterr().out
    assert out.count("主服务：") == 2
    assert opened == ["127.0.0.1"]


def test_print_startup_variants(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    cli._print_startup("127.0.0.1", 8765, 8766)
    out = capsys.readouterr().out
    assert "8765" in out and "8766" in out
    cli._print_startup("0.0.0.0", 8765, 8766)
    out = capsys.readouterr().out
    assert "127.0.0.1" in out and "局域网" in out and "MCP" in out
    monkeypatch.setattr(cli, "_lan_addresses", lambda: ["192.168.1.8"])
    cli._print_startup("0.0.0.0", 8765, 8766, public_host="cubby.example.com")
    out = capsys.readouterr().out
    assert "192.168.1.8:8765" in out and "公开访问" in out
    monkeypatch.setattr(cli, "_lan_addresses", lambda: [])
    cli._print_startup("0.0.0.0", 8765, 8766)
    assert "请使用本机局域网 IP" in capsys.readouterr().out


def test_serve_entry_flow(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    captured = _capture_foreground(monkeypatch)
    args = cli.build_parser().parse_args(["serve", "--home", str(tmp_path / "entry")])
    assert cli.run_serve(args) == 0
    assert len(captured["calls"]) == 1 and captured["calls"][0]["on_ready"] is not None


def test_control_commands_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[tuple[str, Any]] = []
    for name in ("start", "stop", "status", "restart", "mode"):
        monkeypatch.setattr(
            cli_control,
            f"run_{name}",
            lambda args, _name=name: (received.append((_name, args)), 0)[1],
        )
    assert cli.main(["start", "--home", "/h", "--mode", "lan", "--port", "9000", "--timeout", "3", "--json"]) == 0
    assert cli.main(["stop", "--home", "/h", "--json"]) == 0
    assert cli.main(["status", "--home", "/h", "--json"]) == 0
    assert cli.main(["restart", "--home", "/h", "--mode", "local", "--json"]) == 0
    assert cli.main(["mode", "lan", "--home", "/h", "--json"]) == 0
    assert [name for name, _args in received] == ["start", "stop", "status", "restart", "mode"]
    start_args = received[0][1]
    assert (start_args.mode, start_args.port, start_args.timeout, start_args.json) == ("lan", 9000, 3.0, True)
    assert received[4][1].target_mode == "lan" and received[4][1].json is True


def test_missing_command_exits() -> None:
    with pytest.raises(SystemExit):
        cli.main([])


def test_module_entrypoint(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    captured = _capture_foreground(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["cubby", "serve", "--home", str(tmp_path / "entry-home")])
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("cubby_library", run_name="__main__")
    assert exc.value.code == 0
    assert len(captured["calls"]) == 1
    assert (tmp_path / "entry-home" / "logs").is_dir()


def test_module_import_does_not_start_server() -> None:
    module = importlib.import_module("cubby_library.__main__")
    assert module.main is cli.main
