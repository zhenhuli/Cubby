from __future__ import annotations

import json
from pathlib import Path

import pytest

from cubby_library import runtime
from cubby_library.errors import CubbyError


@pytest.fixture(autouse=True)
def _clear_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CUBBY_ENV", raising=False)


def _pointer(tmp_path: Path) -> Path:
    return tmp_path / "config" / "Cubby" / "home.json"


def test_pointer_path_platforms(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert runtime.pointer_path("win32", {"APPDATA": str(tmp_path / "appdata")}) == (
        tmp_path / "appdata" / "Cubby" / "home.json"
    )
    assert runtime.pointer_path("win32", {"APPDATA": str(tmp_path / "appdata"), "CUBBY_ENV": "dev"}) == (
        tmp_path / "appdata" / "Cubby" / "home-dev.json"
    )
    fallback_win = runtime.pointer_path("win32", {})
    assert fallback_win.parts[-4:] == ("AppData", "Roaming", "Cubby", "home.json")
    monkeypatch.setattr(runtime.Path, "home", classmethod(lambda cls: Path("/Users/tester")))
    assert runtime.pointer_path("darwin", {}) == Path("/Users/tester/Library/Application Support/Cubby/home.json")
    assert runtime.pointer_path("darwin", {"CUBBY_ENV": "dev"}) == Path(
        "/Users/tester/Library/Application Support/Cubby/home-dev.json"
    )
    assert runtime.pointer_path("linux", {"XDG_CONFIG_HOME": "/xdg-config"}) == Path("/xdg-config/cubby/home.json")
    assert runtime.pointer_path("linux", {"XDG_CONFIG_HOME": "/xdg-config", "CUBBY_ENV": "dev"}) == Path(
        "/xdg-config/cubby/home-dev.json"
    )
    assert runtime.pointer_path("linux", {}) == Path("/Users/tester/.config/cubby/home.json")
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "env-appdata"))
    monkeypatch.delenv("CUBBY_ENV", raising=False)
    assert runtime.pointer_path() == tmp_path / "env-appdata" / "Cubby" / "home.json"
    monkeypatch.setenv("CUBBY_ENV", "dev")
    assert runtime.pointer_path() == tmp_path / "env-appdata" / "Cubby" / "home-dev.json"


def test_current_environment_defaults_and_validation() -> None:
    assert runtime.current_environment({}) == "prod"
    assert runtime.current_environment({"CUBBY_ENV": ""}) == "prod"
    assert runtime.current_environment({"CUBBY_ENV": " DEV "}) == "dev"
    with pytest.raises(CubbyError) as exc:
        runtime.current_environment({"CUBBY_ENV": "staging"})
    assert exc.value.code == "CONFIG_ERROR"
    assert "CUBBY_ENV" in exc.value.message and "prod" in exc.value.hint and "dev" in exc.value.hint


def test_prod_and_dev_saved_home_are_isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.delenv("CUBBY_ENV", raising=False)
    prod_home = tmp_path / "prod-home"
    runtime.set_saved_home(prod_home)
    assert runtime.pointer_path().name == "home.json"
    assert runtime.resolve_home() == prod_home.resolve()

    monkeypatch.setenv("CUBBY_ENV", "dev")
    assert runtime.pointer_path().name == "home-dev.json"
    assert runtime.load_saved_home() is None
    with pytest.raises(CubbyError) as missing_dev:
        runtime.resolve_home()
    assert "尚未设置" in missing_dev.value.message and "dev" in missing_dev.value.message
    dev_home = tmp_path / "dev-home"
    runtime.set_saved_home(dev_home)
    assert runtime.resolve_home() == dev_home.resolve()
    assert (tmp_path / "appdata" / "Cubby" / "home.json").is_file()
    assert (tmp_path / "appdata" / "Cubby" / "home-dev.json").is_file()

    monkeypatch.delenv("CUBBY_ENV", raising=False)
    assert runtime.resolve_home() == prod_home.resolve()


def test_invalid_environment_rejected_before_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CUBBY_ENV", "staging")
    target = tmp_path / "never-created"
    with pytest.raises(CubbyError) as exc:
        runtime.set_saved_home(target)
    assert exc.value.code == "CONFIG_ERROR" and "CUBBY_ENV" in exc.value.message
    assert not target.exists()


def test_set_and_resolve_saved_home(tmp_path: Path) -> None:
    pointer = _pointer(tmp_path)
    target = tmp_path / "data-home"
    saved = runtime.set_saved_home(target, pointer=pointer)
    assert saved == target.resolve()
    assert pointer.is_file()
    assert json.loads(pointer.read_text(encoding="utf-8")) == {"path": str(target.resolve())}
    for name in runtime.RUNTIME_DIRS:
        assert (saved / name).is_dir()
    assert runtime.load_saved_home(pointer) == target.resolve()
    assert runtime.resolve_home(pointer=pointer) == target.resolve()
    other = tmp_path / "explicit-home"
    assert runtime.resolve_home(other, pointer=pointer) == other.resolve()
    assert not other.exists()
    assert runtime.resolve_home("   ", pointer=pointer) == target.resolve()
    assert runtime.load_saved_home(pointer) == target.resolve()
    (saved / "logs").rmdir()
    assert runtime.resolve_home(pointer=pointer) == target.resolve()


def test_set_saved_home_validates_target(tmp_path: Path) -> None:
    pointer = _pointer(tmp_path)
    with pytest.raises(CubbyError) as empty:
        runtime.set_saved_home("  ", pointer=pointer)
    assert empty.value.code == "INVALID_ARGUMENT"
    file_target = tmp_path / "not-a-dir"
    file_target.write_text("x", encoding="utf-8")
    with pytest.raises(CubbyError) as file_exc:
        runtime.set_saved_home(file_target, pointer=pointer)
    assert file_exc.value.code == "CONFIG_ERROR" and "不是文件夹" in file_exc.value.message
    second = runtime.set_saved_home(str(tmp_path / "second-home"), pointer=pointer)
    assert second == (tmp_path / "second-home").resolve()


def test_load_saved_home_errors(tmp_path: Path) -> None:
    pointer = _pointer(tmp_path)
    assert runtime.load_saved_home(pointer) is None
    pointer.parent.mkdir(parents=True, exist_ok=True)
    pointer.write_text("{bad", encoding="utf-8")
    with pytest.raises(CubbyError) as bad_json:
        runtime.load_saved_home(pointer)
    assert bad_json.value.code == "CONFIG_ERROR" and "损坏" in bad_json.value.message
    for content in ("[]", '{"path": "   "}', '{"other": 1}'):
        pointer.write_text(content, encoding="utf-8")
        with pytest.raises(CubbyError) as bad_shape:
            runtime.load_saved_home(pointer)
        assert bad_shape.value.code == "CONFIG_ERROR" and "path" in bad_shape.value.message
    pointer_dir = tmp_path / "pointer-dir"
    pointer_dir.mkdir()
    with pytest.raises(CubbyError) as read_exc:
        runtime.load_saved_home(pointer_dir)
    assert read_exc.value.code == "CONFIG_ERROR" and "无法读取" in read_exc.value.message


def test_resolve_home_requires_saved_directory_not_legacy_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pointer = _pointer(tmp_path)
    legacy = tmp_path / "legacy-home"
    monkeypatch.setenv("CUBBY_HOME", str(legacy))
    with pytest.raises(CubbyError) as exc:
        runtime.resolve_home(pointer=pointer)
    assert exc.value.code == "CONFIG_ERROR"
    assert "尚未设置" in exc.value.message
    assert "cubby home set" in exc.value.hint and "询问用户" in exc.value.hint
    assert not legacy.exists()


def test_resolve_saved_home_missing_file_or_unwritable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pointer = _pointer(tmp_path)
    pointer.parent.mkdir(parents=True, exist_ok=True)
    missing = tmp_path / "gone"
    pointer.write_text(json.dumps({"path": str(missing)}), encoding="utf-8")
    with pytest.raises(CubbyError) as missing_exc:
        runtime.resolve_home(pointer=pointer)
    assert "不存在" in missing_exc.value.message and "cubby home set" in missing_exc.value.hint

    file_target = tmp_path / "saved-file"
    file_target.write_text("x", encoding="utf-8")
    pointer.write_text(json.dumps({"path": str(file_target)}), encoding="utf-8")
    with pytest.raises(CubbyError) as file_exc:
        runtime.resolve_home(pointer=pointer)
    assert "不是文件夹" in file_exc.value.message

    saved = runtime.set_saved_home(tmp_path / "saved-home", pointer=pointer)

    def _boom(folder: Path) -> None:
        raise OSError("readonly")

    monkeypatch.setattr(runtime, "_probe_directory", _boom)
    with pytest.raises(CubbyError) as unwritable:
        runtime.resolve_home(pointer=pointer)
    assert saved.exists()
    assert "不可写" in unwritable.value.message and "cubby home set" in unwritable.value.hint


def test_set_saved_home_probe_failure_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pointer = _pointer(tmp_path)

    def _boom(folder: Path) -> None:
        raise OSError(13, "permission denied")

    monkeypatch.setattr(runtime, "_probe_directory", _boom)
    with pytest.raises(CubbyError) as exc:
        runtime.set_saved_home(tmp_path / "home", pointer=pointer)
    assert exc.value.code == "CONFIG_ERROR" and "不可写" in exc.value.message
    assert not pointer.exists()


def test_atomic_pointer_write_failure_cleans_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pointer = _pointer(tmp_path)

    def _boom(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(runtime.os, "replace", _boom)
    with pytest.raises(CubbyError) as exc:
        runtime.set_saved_home(tmp_path / "home", pointer=pointer)
    assert exc.value.code == "CONFIG_ERROR" and "无法保存" in exc.value.message
    assert list(pointer.parent.iterdir()) == []


def test_pointer_parent_unwritable_and_ensure_home_failure(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(CubbyError) as pointer_exc:
        runtime.set_saved_home(tmp_path / "home", pointer=blocker / "home.json")
    assert "无法保存" in pointer_exc.value.message
    with pytest.raises(CubbyError) as ensure_exc:
        runtime.ensure_home(blocker)
    assert ensure_exc.value.code == "CONFIG_ERROR" and "无法创建" in ensure_exc.value.message
