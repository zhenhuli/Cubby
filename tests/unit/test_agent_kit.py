"""轻量 Agent 安装脚本（packaging/install.py）的单元测试：检测、venv、pip 回退、启动器、快捷方式与报告。"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import types
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTALL_SCRIPT = ROOT / "packaging" / "install.py"


def _load_install_module(path: Path = INSTALL_SCRIPT) -> types.ModuleType:
    name = f"cubby_install_{abs(hash(str(path)))}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class _Result:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _make_runner(
    outcomes: list[_Result] | None = None, scripts: list[str] | None = None
) -> tuple[Any, list[list[str]]]:
    calls: list[list[str]] = []

    def _run(cmd: list[str], **kwargs: Any) -> _Result:
        calls.append(list(cmd))
        if scripts is not None and cmd[-1].endswith(".ps1"):
            scripts.append(Path(cmd[-1]).read_text(encoding="utf-8-sig"))
        if outcomes:
            return outcomes.pop(0)
        return _Result()

    return _run, calls


def _make_wheel(kit_dir: Path, name: str = "cubby_library-0.1.0-py3-none-any.whl") -> Path:
    kit_dir.mkdir(parents=True, exist_ok=True)
    (kit_dir / "cubby.ico").write_bytes(b"\x00\x00\x01\x00icon")
    wheel = kit_dir / name
    wheel.write_bytes(b"PK\x03\x04fake-wheel")
    return wheel


def _win_venv_creator(venv_dir: Path) -> Path:
    scripts = venv_dir / "Scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    python_exe = scripts / "python.exe"
    python_exe.write_text("", encoding="utf-8")
    (scripts / "pythonw.exe").write_text("", encoding="utf-8")
    return python_exe


def _posix_venv_creator(venv_dir: Path) -> Path:
    bin_dir = venv_dir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    python_exe = bin_dir / "python"
    python_exe.write_text("", encoding="utf-8")
    return python_exe


def test_default_install_root_per_platform() -> None:
    mod = _load_install_module()
    assert mod.default_install_root("win32", {"LOCALAPPDATA": "/local"}) == Path("/local/Cubby")
    assert mod.default_install_root("win32", {"USERPROFILE": "/home/u"}) == Path("/home/u/AppData/Local/Cubby")
    mac_root = mod.default_install_root("darwin", {"HOME": "/Users/u"})
    assert mac_root == Path("/Users/u/Library/Application Support/Cubby")
    assert mod.default_install_root("linux", {"HOME": "/home/u"}) == Path("/home/u/.local/share/Cubby")
    assert mod.default_install_root("linux", {"XDG_DATA_HOME": "/xdg"}) == Path("/xdg/Cubby")


def test_find_wheel_and_version_parsing(tmp_path: Path) -> None:
    mod = _load_install_module()
    assert mod.find_wheel(tmp_path) is None
    _make_wheel(tmp_path, "cubby_library-0.1.0-py3-none-any.whl")
    latest = _make_wheel(tmp_path, "cubby_library-0.2.0-py3-none-any.whl")
    assert mod.find_wheel(tmp_path) == latest
    assert mod.version_from_wheel(latest) == "0.2.0"
    assert mod.version_from_wheel(Path("oddname.whl")) == "unknown"


def test_detect_environment_variants(tmp_path: Path) -> None:
    mod = _load_install_module()
    kit = tmp_path / "kit"
    env = {
        "CUBBY_DESKTOP_DIR": str(tmp_path / "desktop"),
        "CUBBY_PROGRAMS_DIR": str(tmp_path / "programs"),
    }
    missing = mod.detect_environment(tmp_path / "root", kit, platform_name="win32", env=env, python_version=(3, 13, 0))
    assert missing["ok"] is False and missing["wheel"] is None
    assert missing["python"]["ok"] is True and missing["python"]["install_hint"] == ""
    assert missing["shortcuts"] == [str(tmp_path / "desktop" / "Cubby.lnk"), str(tmp_path / "programs" / "Cubby.lnk")]

    _make_wheel(kit)
    ready = mod.detect_environment(tmp_path / "root", kit, platform_name="win32", env=env, python_version=(3, 13, 0))
    assert ready["ok"] is True and ready["installed"] is False and ready["venv_ready"] is False
    old = mod.detect_environment(tmp_path / "root", kit, platform_name="win32", env=env, python_version=(3, 10, 0))
    assert old["ok"] is False and old["python"]["ok"] is False and "3.11" in old["python"]["install_hint"]
    mac = mod.detect_environment(
        tmp_path / "root", kit, platform_name="darwin", env={"HOME": str(tmp_path / "m")}, python_version=(3, 13, 0)
    )
    assert mac["shortcuts"] == [str(tmp_path / "m" / "Desktop" / "Cubby")]


def test_venv_python_paths(tmp_path: Path) -> None:
    mod = _load_install_module()
    venv = tmp_path / "venv"
    assert mod.venv_python(venv, "win32") == venv / "Scripts" / "python.exe"
    assert mod.venv_python(venv, "linux") == venv / "bin" / "python"
    assert mod.venv_pythonw(venv, "win32") == venv / "Scripts" / "python.exe"
    venv.joinpath("Scripts").mkdir(parents=True)
    venv.joinpath("Scripts", "pythonw.exe").write_text("", encoding="utf-8")
    assert mod.venv_pythonw(venv, "win32") == venv / "Scripts" / "pythonw.exe"


def test_write_windows_launcher_files(tmp_path: Path) -> None:
    mod = _load_install_module()
    root = tmp_path / "Cubby"
    home = root / "home"
    venv = root / "venv"
    _win_venv_creator(venv)
    launcher = mod.write_windows_launcher(root, home, venv)
    assert launcher["vbs"] == root / "launchers" / "Cubby.vbs"
    assert launcher["cli"] == root / "launchers" / "cubby.cmd"
    assert launcher["launcher"] == launcher["vbs"]
    vbs = launcher["vbs"].read_text(encoding="utf-8")
    assert f'shell.CurrentDirectory = "{root}"' in vbs
    assert "-m cubby_library desktop" in vbs and f'--home ""{home}""' in vbs
    assert "pythonw.exe" in vbs and ", 0, False" in vbs
    cmd = launcher["cli"].read_text(encoding="utf-8")
    assert f'set "CUBBY_HOME={home}"' in cmd
    assert "python.exe" in cmd and "-m cubby_library %*" in cmd


def test_write_macos_and_posix_launchers(tmp_path: Path) -> None:
    mod = _load_install_module()
    root = tmp_path / "Cubby"
    home = root / "home"
    venv = root / "venv"
    _posix_venv_creator(venv)
    app_dir = tmp_path / "Applications" / "Cubby.app"
    launcher = mod.write_macos_launcher(root, home, venv, app_dir)
    assert launcher["app"] == app_dir and launcher["launcher"] == app_dir
    plist = (app_dir / "Contents" / "Info.plist").read_text(encoding="utf-8")
    assert "<string>Cubby</string>" in plist and "CFBundleExecutable" in plist
    executable = app_dir / "Contents" / "MacOS" / "Cubby"
    script = executable.read_text(encoding="utf-8")
    assert script.startswith("#!/bin/bash") and "-m cubby_library desktop" in script
    assert f'--home "{home}"' in script
    if os.name != "nt":
        assert executable.stat().st_mode & 0o111
    cli_script = launcher["cli"].read_text(encoding="utf-8")
    assert f'export CUBBY_HOME="{home}"' in cli_script and 'cubby_library "$@"' in cli_script

    posix = mod.write_posix_launcher(root, home, venv)
    assert posix["cli"] == root / "launchers" / "cubby" and posix["launcher"] == posix["cli"]
    if os.name != "nt":
        assert posix["cli"].stat().st_mode & 0o111


def test_create_windows_shortcuts_builds_powershell_script(tmp_path: Path) -> None:
    mod = _load_install_module()
    root = tmp_path / "Cubby"
    launchers = root / "launchers"
    launchers.mkdir(parents=True)
    vbs = launchers / "Cubby.vbs"
    vbs.write_text("", encoding="utf-8")
    icon = tmp_path / "cubby.ico"
    icon.write_bytes(b"ico")
    scripts: list[str] = []
    runner, calls = _make_runner(scripts=scripts)
    desktop_dir = tmp_path / "desktop"
    programs_dir = tmp_path / "programs"
    result = mod.create_windows_shortcuts(
        root, launchers, icon, desktop_dir=desktop_dir, programs_dir=programs_dir, runner=runner
    )
    assert result["ok"] is True
    assert result["paths"] == [str(desktop_dir / "Cubby.lnk"), str(programs_dir / "Cubby.lnk")]
    assert calls[0][0].lower().endswith("powershell.exe") or calls[0][0] == "powershell.exe"
    assert "-ExecutionPolicy" in calls[0]
    script = scripts[0]
    assert f"'{desktop_dir / 'Cubby.lnk'}'" in script and f"'{programs_dir / 'Cubby.lnk'}'" in script
    assert f"$sc.TargetPath = '{vbs}'" in script and f"$sc.IconLocation = '{icon}'" in script
    assert f"$sc.WorkingDirectory = '{root}'" in script

    failing, _calls = _make_runner(outcomes=[_Result(2, stderr="denied")])
    bad = mod.create_windows_shortcuts(
        root, launchers, None, desktop_dir=desktop_dir, programs_dir=programs_dir, runner=failing
    )
    assert bad["ok"] is False and "denied" in bad["error"]

    def _broken(cmd: list[str], **kwargs: Any) -> _Result:
        raise OSError("no powershell")

    err = mod.create_windows_shortcuts(
        root, launchers, None, desktop_dir=desktop_dir, programs_dir=programs_dir, runner=_broken
    )
    assert err["ok"] is False and "no powershell" in err["error"]


def test_create_macos_shortcut_symlink(tmp_path: Path) -> None:
    mod = _load_install_module()
    app = tmp_path / "Applications" / "Cubby.app"
    app.mkdir(parents=True)
    desktop = tmp_path / "Desktop"
    first = mod.create_macos_shortcut(app, desktop)
    link = desktop / "Cubby"
    assert first["ok"] is True and (link.is_symlink() or link.is_dir())
    if link.is_symlink():
        assert link.resolve() == app.resolve()
    else:
        assert (link / "Contents" / "Info.plist").is_file()
    second = mod.create_macos_shortcut(app, desktop)
    assert second["ok"] is True and (link.is_symlink() or link.is_dir())


def test_install_wheel_fallback_and_custom_index(tmp_path: Path) -> None:
    mod = _load_install_module()
    wheel = _make_wheel(tmp_path / "kit")
    runner, calls = _make_runner(outcomes=[_Result(1, stderr="official failed"), _Result(0, stdout="ok")])
    result = mod.install_wheel(Path("/venv/python"), wheel, runner=runner)
    assert result == {"ok": True, "attempts": ["default", mod.MIRROR_INDEX_URL], "index": mod.MIRROR_INDEX_URL}
    assert "--index-url" not in calls[0] and mod.MIRROR_INDEX_URL in calls[1]

    custom_runner, custom_calls = _make_runner(outcomes=[_Result(1, stderr="failed")])
    failed = mod.install_wheel(
        Path("/venv/python"), wheel, index_url="https://mirror.example/simple", runner=custom_runner
    )
    assert failed["ok"] is False and failed["attempts"] == ["https://mirror.example/simple"]
    assert "failed" in failed["error"] and len(custom_calls) == 1

    def _timeout(cmd: list[str], **kwargs: Any) -> _Result:
        raise mod.subprocess.TimeoutExpired(cmd, 1)

    noisy = mod.install_wheel(Path("/venv/python"), wheel, index_url="https://x", runner=_timeout)
    assert noisy["ok"] is False and noisy["attempts"] == ["https://x"]


def test_install_kit_windows_full_report(tmp_path: Path) -> None:
    mod = _load_install_module()
    kit = tmp_path / "kit"
    wheel = _make_wheel(kit)
    root = tmp_path / "Cubby"
    env = {
        "CUBBY_DESKTOP_DIR": str(tmp_path / "desktop"),
        "CUBBY_PROGRAMS_DIR": str(tmp_path / "programs"),
    }
    runner, calls = _make_runner()
    report = mod.install_kit(
        root,
        wheel,
        platform_name="win32",
        env=env,
        python_version=(3, 13, 0),
        runner=runner,
        venv_creator=_win_venv_creator,
    )
    assert report["ok"] is True
    assert report["version"] == "0.1.0"
    assert report["install_root"] == str(root) and report["home"] == str(root / "home")
    assert report["cli"] == str(root / "launchers" / "cubby.cmd")
    assert report["launcher"] == str(root / "launchers" / "Cubby.vbs")
    assert report["shortcuts"] == [str(tmp_path / "desktop" / "Cubby.lnk"), str(tmp_path / "programs" / "Cubby.lnk")]
    assert [step["name"] for step in report["steps"]] == ["venv", "deps", "shortcuts", "state"]
    assert all(step["ok"] for step in report["steps"])
    state = json.loads((root / "install-state.json").read_text(encoding="utf-8"))
    assert state["version"] == "0.1.0" and state["wheel"] == wheel.name
    assert any("pip" in cmd for cmd in calls)
    assert any(cmd[-1].endswith("create-shortcuts.ps1") for cmd in calls)
    assert (root / "home").is_dir()


def test_install_kit_optional_models_and_start(tmp_path: Path) -> None:
    mod = _load_install_module()
    kit = tmp_path / "kit"
    wheel = _make_wheel(kit)
    root = tmp_path / "Cubby"
    env = {"CUBBY_DESKTOP_DIR": str(tmp_path / "d"), "CUBBY_PROGRAMS_DIR": str(tmp_path / "p")}
    outcomes = [
        _Result(),
        _Result(),
        _Result(1, stderr="模型下载失败"),
        _Result(0, stdout='{"running": true}'),
    ]
    runner, calls = _make_runner(outcomes=outcomes)
    report = mod.install_kit(
        root,
        wheel,
        platform_name="win32",
        env=env,
        python_version=(3, 13, 0),
        runner=runner,
        venv_creator=_win_venv_creator,
        pull_models=True,
        start=True,
    )
    assert report["ok"] is True
    assert report["models"]["ok"] is False and "模型下载失败" in report["models"]["error"]
    assert report["start"]["ok"] is True
    assert [step["name"] for step in report["steps"]][-2:] == ["models", "start"]
    assert any("models" in cmd and "pull" in cmd and "all" in cmd for cmd in calls)
    assert any("start" in cmd and "--json" in cmd for cmd in calls)


def test_install_kit_failure_and_skip_shortcuts_paths(tmp_path: Path) -> None:
    mod = _load_install_module()
    kit = tmp_path / "kit"
    wheel = _make_wheel(kit)
    old = mod.install_kit(tmp_path / "r1", wheel, platform_name="win32", python_version=(3, 10, 9))
    assert old["ok"] is False and "3.11" in old["hint"] and not (tmp_path / "r1").exists()
    missing = mod.install_kit(tmp_path / "r2", kit / "missing.whl", platform_name="win32", python_version=(3, 13, 0))
    assert missing["ok"] is False and "未找到 wheel" in missing["error"]

    def _broken_creator(venv_dir: Path) -> Path:
        raise RuntimeError("没有 ensurepip")

    broken = mod.install_kit(
        tmp_path / "r3", wheel, platform_name="linux", python_version=(3, 13, 0), venv_creator=_broken_creator
    )
    assert broken["ok"] is False and "创建虚拟环境失败" in broken["error"]

    def _empty_creator(venv_dir: Path) -> Path:
        return venv_dir / "bin" / "python"

    no_python = mod.install_kit(
        tmp_path / "r4", wheel, platform_name="linux", python_version=(3, 13, 0), venv_creator=_empty_creator
    )
    assert no_python["ok"] is False and "未生成解释器" in no_python["error"]

    fail_runner, calls = _make_runner(outcomes=[_Result(1, stderr="net down"), _Result(1, stderr="mirror down")])
    pip_failed = mod.install_kit(
        tmp_path / "r5",
        wheel,
        platform_name="win32",
        env={"CUBBY_DESKTOP_DIR": str(tmp_path / "d"), "CUBBY_PROGRAMS_DIR": str(tmp_path / "p")},
        python_version=(3, 13, 0),
        runner=fail_runner,
        venv_creator=_win_venv_creator,
    )
    assert pip_failed["ok"] is False and pip_failed["error"] == "安装依赖失败"
    assert pip_failed["pip"]["attempts"] == ["default", mod.MIRROR_INDEX_URL]
    assert len(calls) == 2

    runner, calls = _make_runner()
    skipped = mod.install_kit(
        tmp_path / "r6",
        wheel,
        platform_name="win32",
        env={"CUBBY_DESKTOP_DIR": str(tmp_path / "d"), "CUBBY_PROGRAMS_DIR": str(tmp_path / "p")},
        python_version=(3, 13, 0),
        runner=runner,
        venv_creator=_win_venv_creator,
        create_shortcuts=False,
    )
    assert skipped["ok"] is True and skipped["shortcuts"] == []
    assert not any("powershell" in cmd[0].lower() for cmd in calls)


def test_install_kit_macos_and_linux_paths(tmp_path: Path) -> None:
    mod = _load_install_module()
    kit = tmp_path / "kit"
    wheel = _make_wheel(kit)
    mac_home = tmp_path / "mac-home"
    runner, _calls = _make_runner()
    mac = mod.install_kit(
        mac_home / "install",
        wheel,
        platform_name="darwin",
        env={"HOME": str(mac_home)},
        python_version=(3, 13, 0),
        runner=runner,
        venv_creator=_posix_venv_creator,
    )
    assert mac["ok"] is True
    assert mac["launcher"] == str(mac_home / "Applications" / "Cubby.app")
    assert mac["shortcuts"] == [str(mac_home / "Desktop" / "Cubby")]
    assert Path(mac["shortcuts"][0]).exists()
    assert mac["cli"] == str(mac_home / "install" / "launchers" / "cubby")

    linux_runner, _calls = _make_runner()
    linux = mod.install_kit(
        tmp_path / "linux-install",
        wheel,
        platform_name="linux",
        env={"HOME": str(tmp_path / "lh")},
        python_version=(3, 13, 0),
        runner=linux_runner,
        venv_creator=_posix_venv_creator,
    )
    assert linux["ok"] is True and linux["shortcuts"] == []
    assert linux["cli"] == str(tmp_path / "linux-install" / "launchers" / "cubby")
    assert linux["launcher"] == linux["cli"]


def test_format_lines_variants() -> None:
    mod = _load_install_module()
    check_fail = {
        "ok": False,
        "python": {"version": "3.10.0", "ok": False, "install_hint": "请安装 3.11"},
        "wheel": None,
        "install_root": "/r",
        "installed": False,
    }
    text = "\n".join(mod._format_lines(check_fail))
    assert "检测未通过" in text and "请安装 3.11" in text
    check_no_wheel = {
        "ok": False,
        "python": {"version": "3.13.0", "ok": True, "install_hint": ""},
        "wheel": None,
        "install_root": "/r",
        "installed": False,
    }
    assert "未找到 wheel" in "\n".join(mod._format_lines(check_no_wheel))
    error_lines = mod._format_lines({"ok": False, "error": "安装依赖失败", "hint": "换镜像"})
    assert error_lines == ["失败：安装依赖失败", "提示：换镜像"]
    ok_report = {
        "ok": True,
        "version": "0.1.0",
        "install_root": "/r",
        "home": "/r/home",
        "cli": "/r/launchers/cubby.cmd",
        "launcher": "/r/launchers/Cubby.vbs",
        "shortcuts": ["/desktop/Cubby.lnk"],
        "shortcut_warning": "权限不足",
        "models": {"ok": False},
        "start": {"ok": True},
    }
    lines = "\n".join(mod._format_lines(ok_report))
    assert "Cubby 已安装" in lines and "快捷方式创建失败" in lines
    assert "模型拉取：失败" in lines and "启动服务：成功" in lines


def test_main_check_and_install_entry(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    kit = tmp_path / "kit"
    _make_wheel(kit)
    script = kit / "install.py"
    script.write_text(INSTALL_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    mod = _load_install_module(script)
    root = tmp_path / "root"
    assert mod.main(["--check", "--json", "--install-root", str(root)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["wheel"] == str(kit / "cubby_library-0.1.0-py3-none-any.whl")
    assert mod.main(["--check", "--install-root", str(root)]) == 0
    assert "检测通过" in capsys.readouterr().out

    captured: list[dict[str, Any]] = []

    def _fake_install(root_arg: Path, wheel_arg: Path, **kwargs: Any) -> dict[str, Any]:
        captured.append({"root": root_arg, "wheel": wheel_arg, "kwargs": kwargs})
        return {
            "ok": True,
            "version": "0.1.0",
            "install_root": str(root_arg),
            "home": str(root_arg / "home"),
            "cli": "/cli",
            "launcher": "/launcher",
            "shortcuts": [],
        }

    mod.install_kit = _fake_install
    install_argv = ["--json", "--pull-models", "--start", "--index-url", "https://m", "--install-root", str(root)]
    assert mod.main(install_argv) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert captured[0]["wheel"] == kit / "cubby_library-0.1.0-py3-none-any.whl"
    kwargs = captured[0]["kwargs"]
    assert kwargs["index_url"] == "https://m" and kwargs["pull_models"] is True and kwargs["start"] is True
    assert kwargs["create_shortcuts"] is True
    assert mod.main(["--no-shortcuts", "--install-root", str(root)]) == 0
    assert captured[1]["kwargs"]["create_shortcuts"] is False
    capsys.readouterr()

    empty_kit = tmp_path / "empty-kit"
    empty_kit.mkdir()
    (empty_kit / "install.py").write_text(INSTALL_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    mod2 = _load_install_module(empty_kit / "install.py")
    assert mod2.main(["--json", "--install-root", str(root)]) == 1
    missing_report = json.loads(capsys.readouterr().out)
    assert missing_report["ok"] is False and "未找到 wheel" in missing_report["error"]
