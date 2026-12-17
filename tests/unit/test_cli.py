from __future__ import annotations

import importlib
import runpy
import sys
from pathlib import Path

import pytest
import uvicorn

from cubby_library.interfaces import cli


def test_serve_invokes_uvicorn(monkeypatch, tmp_path: Path) -> None:
    calls: list[tuple[object, str, int]] = []

    def fake_run(app: object, *, host: str, port: int) -> None:
        calls.append((app, host, port))

    monkeypatch.setattr(cli.uvicorn, "run", fake_run)
    code = cli.main(["serve", "--home", str(tmp_path / "home"), "--host", "0.0.0.0", "--port", "9999"])
    assert code == 0
    assert len(calls) == 1
    app, host, port = calls[0]
    assert app is not None
    assert host == "0.0.0.0"
    assert port == 9999
    assert (tmp_path / "home" / "data").is_dir()
    assert (tmp_path / "home" / "models").is_dir()


def test_serve_defaults(monkeypatch, tmp_path: Path) -> None:
    calls: list[tuple[str, int]] = []

    def fake_run(app: object, *, host: str, port: int) -> None:
        calls.append((host, port))

    monkeypatch.setattr(cli.uvicorn, "run", fake_run)
    monkeypatch.setattr(cli, "resolve_home", lambda _explicit: tmp_path)
    code = cli.main(["serve"])
    assert code == 0
    assert calls == [("127.0.0.1", 8765)]


def test_missing_command_exits() -> None:
    with pytest.raises(SystemExit):
        cli.main([])


def test_module_entrypoint(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(uvicorn, "run", lambda app, *, host, port: None)
    monkeypatch.setattr(sys, "argv", ["cubby", "serve", "--home", str(tmp_path / "entry-home")])
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("cubby_library", run_name="__main__")
    assert exc.value.code == 0
    assert (tmp_path / "entry-home" / "logs").is_dir()


def test_module_import_does_not_start_server() -> None:
    module = importlib.import_module("cubby_library.__main__")
    assert module.main is cli.main
