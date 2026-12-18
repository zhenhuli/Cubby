"""打包脚本 scripts/build_agent_kit.py 的单元测试：版本读取、图标生成与套件 zip 内容。"""

from __future__ import annotations

import importlib.util
import sys
import types
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "build_agent_kit.py"


def _load_build_module() -> types.ModuleType:
    name = "cubby_build_agent_kit_mod"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_project_version_reads_pyproject() -> None:
    mod = _load_build_module()
    version = mod.project_version()
    assert version and version[0].isdigit() and version.count(".") >= 1


def test_build_icon_creates_ico(tmp_path: Path) -> None:
    mod = _load_build_module()
    target = tmp_path / "packaging" / "cubby.ico"
    target.parent.mkdir(parents=True)
    mod.build_icon(target)
    assert target.is_file()
    assert target.read_bytes()[:4] == b"\x00\x00\x01\x00"
    assert target.stat().st_size > 100


def test_build_wheel_falls_back_to_isolated_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_build_module()
    calls: list[list[str]] = []

    def _fake_run(cmd: list[str], check: bool = False) -> types.SimpleNamespace:
        calls.append(cmd)
        if "--no-build-isolation" in cmd:
            return types.SimpleNamespace(returncode=2)
        wheel = tmp_path / "cubby_library-1.2.3-py3-none-any.whl"
        wheel.write_bytes(b"PK")
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(mod.subprocess, "run", _fake_run)
    wheel = mod.build_wheel(tmp_path)
    assert wheel.name == "cubby_library-1.2.3-py3-none-any.whl"
    assert len(calls) == 2
    assert "--no-build-isolation" in calls[0] and "--no-build-isolation" not in calls[1]
    assert "--no-deps" in calls[1] and str(tmp_path) in calls[1]


def test_build_wheel_raises_when_both_attempts_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_build_module()
    monkeypatch.setattr(mod.subprocess, "run", lambda cmd, check=False: types.SimpleNamespace(returncode=1))
    with pytest.raises(RuntimeError, match="构建 wheel 失败"):
        mod.build_wheel(tmp_path)


def test_build_kit_assembles_zip(tmp_path: Path) -> None:
    mod = _load_build_module()
    wheel = tmp_path / "dist" / "cubby_library-9.9.9-py3-none-any.whl"
    wheel.parent.mkdir(parents=True)
    wheel.write_bytes(b"PK\x03\x04wheel-bytes")
    out_dir = tmp_path / "out"
    kit = mod.build_kit(out_dir, wheel=wheel, version="9.9.9")
    assert kit == out_dir / "Cubby-9.9.9-agent-kit.zip"
    prefix = "Cubby-9.9.9-agent-kit/"
    with zipfile.ZipFile(kit) as archive:
        names = sorted(archive.namelist())
        assert names == sorted(
            [
                prefix + "install.py",
                prefix + "AGENT-INSTALL.md",
                prefix + "cubby.ico",
                prefix + "cubby_library-9.9.9-py3-none-any.whl",
            ]
        )
        assert archive.read(prefix + "install.py") == (ROOT / "packaging" / "install.py").read_bytes()
        assert archive.read(prefix + "AGENT-INSTALL.md") == (ROOT / "packaging" / "AGENT-INSTALL.md").read_bytes()
        assert archive.read(prefix + "cubby.ico")[:4] == b"\x00\x00\x01\x00"
        assert archive.read(prefix + "cubby_library-9.9.9-py3-none-any.whl") == b"PK\x03\x04wheel-bytes"


def test_main_builds_kit_with_injected_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_build_module()
    built: list[Path] = []

    def _fake_kit(out_dir: Path, *, wheel: Path | None = None, version: str | None = None) -> Path:
        built.append(out_dir)
        version = version or mod.project_version()
        out_dir.mkdir(parents=True, exist_ok=True)
        kit = out_dir / f"Cubby-{version}-agent-kit.zip"
        kit.write_bytes(b"PK")
        return kit

    monkeypatch.setattr(mod, "build_kit", _fake_kit)
    out_dir = tmp_path / "out"
    assert mod.main(["--out", str(out_dir)]) == 0
    assert built == [out_dir]
    out = capsys.readouterr().out
    assert str(out_dir / f"Cubby-{mod.project_version()}-agent-kit.zip") in out
