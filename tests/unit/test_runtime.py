from __future__ import annotations

from pathlib import Path

from cubby_library import runtime


def test_resolve_home_explicit(tmp_path: Path) -> None:
    target = tmp_path / "explicit-home"
    assert runtime.resolve_home(target) == target.resolve()
    assert runtime.resolve_home(str(target)) == target.resolve()


def test_resolve_home_prefers_env(tmp_path: Path, monkeypatch) -> None:
    env_home = tmp_path / "env-home"
    monkeypatch.setenv("CUBBY_HOME", str(env_home))
    assert runtime.resolve_home("") == env_home.resolve()
    assert runtime.resolve_home() == env_home.resolve()


def test_resolve_home_default(monkeypatch) -> None:
    monkeypatch.delenv("CUBBY_HOME", raising=False)
    assert runtime.resolve_home() == runtime.default_home()


def test_ensure_home_creates_directories(tmp_path: Path) -> None:
    home = tmp_path / "cubby-home"
    runtime.ensure_home(home)
    for name in runtime.RUNTIME_DIRS:
        assert (home / name).is_dir()
    runtime.ensure_home(home)
    assert (home / "data").is_dir()
