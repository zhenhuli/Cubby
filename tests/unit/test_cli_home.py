from __future__ import annotations

import json
from pathlib import Path

import pytest

from cubby_library import runtime
from cubby_library.interfaces import cli


def _patch_pointer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, environment: str = "prod") -> Path:
    if environment == "prod":
        monkeypatch.delenv("CUBBY_ENV", raising=False)
    else:
        monkeypatch.setenv("CUBBY_ENV", environment)
    filename = "home.json" if environment == "prod" else "home-dev.json"
    pointer = tmp_path / "appdata" / "Cubby" / filename
    monkeypatch.setattr(runtime, "pointer_path", lambda: pointer)
    return pointer


def test_home_set_then_show_text_and_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pointer = _patch_pointer(monkeypatch, tmp_path)
    home = tmp_path / "data-home"
    assert cli.main(["home", "set", str(home)]) == 0
    out = capsys.readouterr().out
    assert str(home.resolve()) in out and str(pointer) in out and "环境：prod" in out
    assert pointer.is_file()

    assert cli.main(["home", "show"]) == 0
    text = capsys.readouterr().out
    assert str(home.resolve()) in text and "已保存" in text and str(pointer) in text and "环境：prod" in text

    assert cli.main(["home", "show", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "configured": True,
        "environment": "prod",
        "home": str(home.resolve()),
        "source": "saved",
        "pointer": str(pointer),
        "pointer_exists": True,
    }

    other = tmp_path / "explicit-home"
    assert cli.main(["home", "show", "--home", str(other)]) == 0
    explicit_text = capsys.readouterr().out
    assert str(other.resolve()) in explicit_text and "命令行 --home" in explicit_text
    assert cli.main(["home", "show", "--home", str(other), "--json"]) == 0
    explicit_json = json.loads(capsys.readouterr().out)
    assert explicit_json["source"] == "--home" and explicit_json["home"] == str(other.resolve())
    assert json.loads(pointer.read_text(encoding="utf-8")) == {"path": str(home.resolve())}


def test_home_show_unconfigured_text_and_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pointer = _patch_pointer(monkeypatch, tmp_path)
    assert cli.main(["home", "show"]) == 1
    out = capsys.readouterr().out
    assert "尚未设置" in out and "cubby home set" in out and str(pointer) in out

    assert cli.main(["home", "show", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["configured"] is False
    assert payload["environment"] == "prod"
    assert payload["pointer"] == str(pointer)
    assert "cubby home set" in payload["hint"]


def test_home_dev_environment_uses_separate_pointer_and_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pointer = _patch_pointer(monkeypatch, tmp_path, environment="dev")
    home = tmp_path / "dev-home"
    assert cli.main(["home", "set", str(home)]) == 0
    out = capsys.readouterr().out
    assert "环境：dev" in out and str(pointer) in out
    assert pointer.name == "home-dev.json" and pointer.is_file()
    assert not (pointer.parent / "home.json").exists()

    assert cli.main(["home", "show", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["environment"] == "dev"
    assert payload["home"] == str(home.resolve())


def test_home_show_rejects_invalid_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _patch_pointer(monkeypatch, tmp_path)
    monkeypatch.setenv("CUBBY_ENV", "staging")
    assert cli.main(["home", "show"]) == 1
    err = capsys.readouterr().err
    assert "CUBBY_ENV" in err and "prod" in err and "dev" in err


def test_home_show_corrupt_pointer_and_commands_require_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pointer = _patch_pointer(monkeypatch, tmp_path)
    pointer.parent.mkdir(parents=True, exist_ok=True)
    pointer.write_text("{bad", encoding="utf-8")
    assert cli.main(["home", "show"]) == 1
    err = capsys.readouterr().err
    assert "错误：" in err and "损坏" in err and "cubby home set" in err

    pointer.unlink()
    assert cli.main(["doctor"]) == 1
    doctor_err = capsys.readouterr().err
    assert "错误：" in doctor_err and "尚未设置" in doctor_err and "cubby home set" in doctor_err
