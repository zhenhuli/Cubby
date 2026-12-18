#!/usr/bin/env python3
"""Cubby 轻量 Agent 安装脚本：检测环境、建 venv、在线安装依赖、生成启动器与快捷方式。

在解压后的安装套件目录中由 Agent 运行；脚本只依赖 Python 标准库，不导入 cubby_library。
用法：python install.py --check --json
      python install.py --json --pull-models --start
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import venv
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

MIN_PYTHON = (3, 11)
MIRROR_INDEX_URL = "https://pypi.tuna.tsinghua.edu.cn/simple"
PIP_TIMEOUT = 900
MODELS_TIMEOUT = 1800
RUNNER = Callable[..., "subprocess.CompletedProcess[str]"]


def python_install_hint() -> str:
    """Python 版本不足时给 Agent 的处置建议。"""
    return (
        "请先安装 Python 3.11 或更高版本：Windows 可运行 winget install -e --id Python.Python.3.12，"
        "macOS 可运行 brew install python@3.12，或从 python.org 下载安装；完成后重新运行 install.py --check --json"
    )


def default_install_root(platform_name: str | None = None, env: Mapping[str, str] | None = None) -> Path:
    """按平台的每用户目录确定安装根（Windows:%LOCALAPPDATA%\\Cubby；macOS:~/Library/Application Support/Cubby）。"""
    plat = platform_name or sys.platform
    effective = os.environ if env is None else env
    home = Path(effective.get("HOME") or effective.get("USERPROFILE") or str(Path.home()))
    if plat == "win32":
        base = effective.get("LOCALAPPDATA")
        return (Path(base) / "Cubby") if base else (home / "AppData" / "Local" / "Cubby")
    if plat == "darwin":
        return home / "Library" / "Application Support" / "Cubby"
    xdg = effective.get("XDG_DATA_HOME")
    return (Path(xdg) / "Cubby") if xdg else (home / ".local" / "share" / "Cubby")


def find_wheel(kit_dir: Path) -> Path | None:
    """在安装套件目录中查找 cubby_library 的 wheel。"""
    wheels = sorted(kit_dir.glob("cubby_library-*.whl"))
    return wheels[-1] if wheels else None


def version_from_wheel(wheel: Path) -> str:
    """从 wheel 文件名解析版本号（cubby_library-<版本>-...whl）。"""
    parts = wheel.name.split("-")
    return parts[1] if len(parts) > 1 else "unknown"


def venv_python(venv_dir: Path, platform_name: str | None = None) -> Path:
    plat = platform_name or sys.platform
    if plat == "win32":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def venv_pythonw(venv_dir: Path, platform_name: str | None = None) -> Path:
    """Windows 无控制台解释器；不存在时回退 python.exe。"""
    python_exe = venv_python(venv_dir, platform_name)
    windowed = python_exe.with_name("pythonw.exe")
    return windowed if windowed.is_file() else python_exe


def shortcut_dirs(platform_name: str, env: Mapping[str, str]) -> dict[str, Path]:
    """快捷方式目标目录：支持 CUBBY_DESKTOP_DIR / CUBBY_PROGRAMS_DIR 覆盖（便于测试与定制）。"""
    home = Path(env.get("HOME") or env.get("USERPROFILE") or str(Path.home()))
    if platform_name == "win32":
        desktop = env.get("CUBBY_DESKTOP_DIR") or str(_windows_special_dir(0x10, home))
        programs = env.get("CUBBY_PROGRAMS_DIR") or str(_windows_special_dir(0x02, home))
        return {"desktop": Path(desktop), "programs": Path(programs)}
    return {"desktop": Path(env.get("CUBBY_DESKTOP_DIR") or str(home / "Desktop")), "apps": home / "Applications"}


def _windows_special_dir(csidl: int, fallback_home: Path) -> Path:
    if os.name == "nt":
        try:
            import ctypes

            buffer = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buffer) == 0 and buffer.value:
                return Path(buffer.value)
        except Exception:  # 兜底路径：读取系统已知目录失败时退回用户目录下的标准位置
            pass
    if csidl == 0x10:
        return fallback_home / "Desktop"
    return fallback_home / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def detect_environment(
    install_root: Path,
    kit_dir: Path,
    *,
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    python_version: tuple[int, ...] | None = None,
) -> dict[str, Any]:
    """只检测不修改：报告 Python、wheel、安装根与当前安装状态。"""
    plat = platform_name or sys.platform
    effective = os.environ if env is None else env
    version = tuple(python_version or tuple(sys.version_info[:3]))
    wheel = find_wheel(kit_dir)
    python_ok = version >= MIN_PYTHON
    dirs = shortcut_dirs(plat, effective)
    if plat == "win32":
        shortcuts = [str(dirs["desktop"] / "Cubby.lnk"), str(dirs["programs"] / "Cubby.lnk")]
    else:
        shortcuts = [str(dirs["desktop"] / "Cubby")]
    return {
        "ok": python_ok and wheel is not None,
        "platform": plat,
        "python": {
            "version": ".".join(str(part) for part in version),
            "ok": python_ok,
            "install_hint": "" if python_ok else python_install_hint(),
        },
        "kit_dir": str(kit_dir),
        "wheel": str(wheel) if wheel is not None else None,
        "install_root": str(install_root),
        "home": str(install_root / "home"),
        "venv_ready": venv_python(install_root / "venv", plat).is_file(),
        "installed": (install_root / "install-state.json").is_file(),
        "shortcuts": shortcuts,
    }


def create_venv(venv_dir: Path) -> Path:
    """创建带 pip 的虚拟环境（已存在则复用），返回解释器路径。"""
    target = venv_python(venv_dir)
    if not target.is_file():
        venv.EnvBuilder(with_pip=True, clear=False).create(str(venv_dir))
    return target


def install_wheel(
    python_exe: Path,
    wheel: Path,
    *,
    index_url: str | None = None,
    runner: RUNNER | None = None,
) -> dict[str, Any]:
    """用 venv 的 pip 安装 wheel；未指定镜像时先默认源、失败后回退清华镜像重试一次。"""
    run = runner or subprocess.run
    indexes = [index_url] if index_url else ["", MIRROR_INDEX_URL]
    attempts: list[str] = []
    last_error = ""
    for index in indexes:
        cmd = [str(python_exe), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade"]
        if index:
            cmd += ["--index-url", index]
        cmd.append(str(wheel))
        attempts.append(index or "default")
        try:
            result = run(cmd, capture_output=True, text=True, timeout=PIP_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as exc:
            last_error = str(exc)
            continue
        if result.returncode == 0:
            return {"ok": True, "attempts": attempts, "index": index or "default"}
        last_error = str(result.stderr or result.stdout or "").strip()[-500:]
    return {"ok": False, "attempts": attempts, "error": last_error or "pip install 失败"}


def _vbs_quote(value: str) -> str:
    return value.replace('"', '""')


def _ps_quote(value: str) -> str:
    return value.replace("'", "''")


def write_windows_launcher(root: Path, home: Path, venv_dir: Path) -> dict[str, Path]:
    """生成 Windows 启动器：隐藏窗口的 Cubby.vbs（快捷方式目标）与设 CUBBY_HOME 的 cubby.cmd（CLI 入口）。"""
    launchers = root / "launchers"
    launchers.mkdir(parents=True, exist_ok=True)
    pythonw = str(venv_pythonw(venv_dir, "win32"))
    vbs = launchers / "Cubby.vbs"
    run_line = (
        f'shell.Run """{_vbs_quote(pythonw)}"" -m cubby_library desktop --home ""{_vbs_quote(str(home))}""", 0, False'
    )
    vbs.write_text(
        "' Cubby 桌面启动器（安装脚本生成）：隐藏控制台启动 WebUI 应用窗口，关闭窗口即停止服务。\n"
        "Option Explicit\n"
        "Dim shell\n"
        'Set shell = CreateObject("WScript.Shell")\n'
        f'shell.CurrentDirectory = "{_vbs_quote(str(root))}"\n'
        f"{run_line}\n",
        encoding="utf-8",
    )
    cmd_wrapper = launchers / "cubby.cmd"
    python_exe = venv_python(venv_dir, "win32")
    cmd_wrapper.write_text(
        f'@echo off\r\nsetlocal\r\nset "CUBBY_HOME={home}"\r\n"{python_exe}" -m cubby_library %*\r\n',
        encoding="utf-8",
    )
    return {"vbs": vbs, "cli": cmd_wrapper, "launcher": vbs}


def write_macos_launcher(root: Path, home: Path, venv_dir: Path, app_dir: Path) -> dict[str, Path]:
    """生成 macOS 启动器：~/Applications/Cubby.app 应用包与设置 CUBBY_HOME 的 cubby 脚本。"""
    launchers = root / "launchers"
    launchers.mkdir(parents=True, exist_ok=True)
    python_exe = str(venv_python(venv_dir, "darwin"))
    cli = launchers / "cubby"
    script = f'#!/bin/sh\nexport CUBBY_HOME="{home}"\nexec "{python_exe}" -m cubby_library "$@"\n'
    cli.write_text(script, encoding="utf-8")
    cli.chmod(0o755)
    contents = app_dir / "Contents"
    macos = contents / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    info_plist = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n<dict>\n'
        "  <key>CFBundleName</key><string>Cubby</string>\n"
        "  <key>CFBundleIdentifier</key><string>local.cubby.desktop</string>\n"
        "  <key>CFBundleExecutable</key><string>Cubby</string>\n"
        "  <key>CFBundlePackageType</key><string>APPL</string>\n"
        "  <key>CFBundleVersion</key><string>1.0</string>\n"
        "  <key>LSMinimumSystemVersion</key><string>11.0</string>\n"
        "</dict>\n</plist>\n"
    )
    (contents / "Info.plist").write_text(info_plist, encoding="utf-8")
    executable = macos / "Cubby"
    executable.write_text(
        f'#!/bin/bash\nexec "{python_exe}" -m cubby_library desktop --home "{home}"\n', encoding="utf-8"
    )
    executable.chmod(0o755)
    return {"app": app_dir, "cli": cli, "launcher": app_dir}


def write_posix_launcher(root: Path, home: Path, venv_dir: Path) -> dict[str, Path]:
    """Linux 等平台的命令行启动脚本（不创建快捷方式）。"""
    launchers = root / "launchers"
    launchers.mkdir(parents=True, exist_ok=True)
    cli = launchers / "cubby"
    python_exe = str(venv_python(venv_dir, "linux"))
    script = f'#!/bin/sh\nexport CUBBY_HOME="{home}"\nexec "{python_exe}" -m cubby_library "$@"\n'
    cli.write_text(script, encoding="utf-8")
    cli.chmod(0o755)
    return {"cli": cli, "launcher": cli}


def _write_ps1(targets: Sequence[Path], vbs: Path, root: Path, icon: Path | None, working: Path) -> Path:
    icon_value = str(icon) if icon is not None and icon.is_file() else str(vbs)
    lines = ["$ws = New-Object -ComObject WScript.Shell"]
    for target in targets:
        lines += [
            f"$sc = $ws.CreateShortcut('{_ps_quote(str(target))}')",
            f"$sc.TargetPath = '{_ps_quote(str(vbs))}'",
            f"$sc.WorkingDirectory = '{_ps_quote(str(root))}'",
            "$sc.Description = 'Cubby 素材库'",
            f"$sc.IconLocation = '{_ps_quote(icon_value)}'",
            "$sc.Save()",
        ]
    script = working / "create-shortcuts.ps1"
    script.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return script


def create_windows_shortcuts(
    root: Path,
    launchers_dir: Path,
    icon: Path | None,
    *,
    desktop_dir: Path,
    programs_dir: Path,
    runner: RUNNER | None = None,
) -> dict[str, Any]:
    """在桌面与开始菜单创建 Cubby.lnk，指向隐藏窗口的 Cubby.vbs；返回创建结果。"""
    run = runner or subprocess.run
    vbs = launchers_dir / "Cubby.vbs"
    desktop_dir.mkdir(parents=True, exist_ok=True)
    programs_dir.mkdir(parents=True, exist_ok=True)
    targets = [desktop_dir / "Cubby.lnk", programs_dir / "Cubby.lnk"]
    powershell = "powershell.exe" if os.name == "nt" else "pwsh"
    with tempfile.TemporaryDirectory(prefix="cubby-shortcut-") as tmp:
        script = _write_ps1(targets, vbs, root, icon, Path(tmp))
        try:
            result = run(
                [
                    powershell,
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-File",
                    str(script),
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"ok": False, "paths": [str(item) for item in targets], "error": str(exc)}
    return {
        "ok": result.returncode == 0,
        "paths": [str(item) for item in targets],
        "error": "" if result.returncode == 0 else str(result.stderr or result.stdout or "").strip()[-500:],
    }


def create_macos_shortcut(app_path: Path, desktop_dir: Path) -> dict[str, Any]:
    """在桌面创建指向 ~/Applications/Cubby.app 的链接（已存在时不覆盖；系统不支持符号链接时复制应用包）。"""
    desktop_dir.mkdir(parents=True, exist_ok=True)
    link = desktop_dir / "Cubby"
    if link.exists() or link.is_symlink():
        return {"ok": True, "paths": [str(link)], "error": ""}
    try:
        link.symlink_to(app_path)
    except OSError:
        if link.is_symlink() or link.exists():
            return {"ok": True, "paths": [str(link)], "error": ""}
        try:
            if app_path.is_dir():
                shutil.copytree(app_path, link, symlinks=True)
            else:
                shutil.copy2(app_path, link)
        except OSError as exc:
            return {"ok": False, "paths": [str(link)], "error": str(exc)}
    return {"ok": True, "paths": [str(link)], "error": ""}


def _run_step(cmd: list[str], runner: RUNNER, timeout: float) -> dict[str, Any]:
    try:
        result = runner(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": str(exc)}
    if result.returncode == 0:
        return {"ok": True, "detail": str(result.stdout or "").strip()[-500:]}
    return {"ok": False, "error": str(result.stderr or result.stdout or "").strip()[-500:] or "命令执行失败"}


def _write_install_state(root: Path, wheel: Path, platform_name: str) -> None:
    payload = {
        "version": version_from_wheel(wheel),
        "wheel": wheel.name,
        "platform": platform_name,
        "installed_at": datetime.now().astimezone().isoformat(),
    }
    path = root / "install-state.json"
    tmp = path.with_name("install-state.json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _install_launchers(
    plat: str,
    root: Path,
    home: Path,
    venv_dir: Path,
    icon: Path,
    effective: Mapping[str, str],
    create_shortcuts: bool,
    run: RUNNER,
) -> tuple[dict[str, Path], list[str], str, list[dict[str, Any]]]:
    """生成平台启动器与快捷方式，返回 (launcher, shortcuts, warning, steps)。"""
    if plat == "win32":
        launcher = write_windows_launcher(root, home, venv_dir)
        if not create_shortcuts:
            return launcher, [], "", []
        dirs = shortcut_dirs(plat, effective)
        result = create_windows_shortcuts(
            root, root / "launchers", icon, desktop_dir=dirs["desktop"], programs_dir=dirs["programs"], runner=run
        )
        step = {"name": "shortcuts", "ok": bool(result["ok"]), "detail": "; ".join(result["paths"])}
        return launcher, result["paths"], str(result.get("error") or ""), [step]
    if plat == "darwin":
        dirs = shortcut_dirs(plat, effective)
        launcher = write_macos_launcher(root, home, venv_dir, dirs["apps"] / "Cubby.app")
        if not create_shortcuts:
            return launcher, [], "", []
        result = create_macos_shortcut(launcher["app"], dirs["desktop"])
        step = {"name": "shortcuts", "ok": bool(result["ok"]), "detail": "; ".join(result["paths"])}
        return launcher, result["paths"], "", [step]
    return write_posix_launcher(root, home, venv_dir), [], "", []


def install_kit(
    install_root: Path,
    wheel: Path,
    *,
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    python_version: tuple[int, ...] | None = None,
    runner: RUNNER | None = None,
    venv_creator: Callable[[Path], Path] | None = None,
    index_url: str | None = None,
    create_shortcuts: bool = True,
    pull_models: bool = False,
    start: bool = False,
) -> dict[str, Any]:
    """执行完整安装：venv → pip 安装 wheel → 启动器 → 快捷方式 → 可选拉模型/启动；返回 JSON 报告。"""
    run = runner or subprocess.run
    plat = platform_name or sys.platform
    effective = os.environ if env is None else env
    version = tuple(python_version or tuple(sys.version_info[:3]))
    if version < MIN_PYTHON:
        return {
            "ok": False,
            "error": "Python 版本过低（需要 3.11 及以上）",
            "hint": python_install_hint(),
            "python": {"version": ".".join(str(part) for part in version), "ok": False},
        }
    if not wheel.is_file():
        return {
            "ok": False,
            "error": f"未找到 wheel 安装包：{wheel}",
            "hint": "确认安装套件已完整解压，或用 --wheel 指定",
        }
    root = install_root
    home = root / "home"
    venv_dir = root / "venv"
    root.mkdir(parents=True, exist_ok=True)
    home.mkdir(parents=True, exist_ok=True)
    steps: list[dict[str, Any]] = []
    creator = venv_creator or create_venv
    try:
        python_exe = creator(venv_dir)
    except Exception as exc:  # 虚拟环境创建失败原因多种（权限/磁盘/缺 ensurepip），统一报告给 Agent
        return {
            "ok": False,
            "error": f"创建虚拟环境失败：{exc}",
            "hint": "检查安装目录写权限与磁盘空间",
            "steps": steps,
        }
    if not python_exe.is_file():
        return {"ok": False, "error": "创建虚拟环境失败：未生成解释器", "hint": "检查安装目录写权限", "steps": steps}
    steps.append({"name": "venv", "ok": True, "detail": str(venv_dir)})
    pip_result = install_wheel(python_exe, wheel, index_url=index_url, runner=run)
    if not pip_result["ok"]:
        return {
            "ok": False,
            "error": "安装依赖失败",
            "hint": "检查网络或代理，或用 --index-url 指定可用镜像源后重试",
            "pip": pip_result,
            "steps": steps,
        }
    steps.append({"name": "deps", "ok": True, "detail": "镜像：" + str(pip_result.get("index"))})
    launcher, shortcuts, shortcut_warning, launcher_steps = _install_launchers(
        plat, root, home, venv_dir, wheel.parent / "cubby.ico", effective, create_shortcuts, run
    )
    steps.extend(launcher_steps)
    _write_install_state(root, wheel, plat)
    steps.append({"name": "state", "ok": True, "detail": str(root / "install-state.json")})
    report: dict[str, Any] = {
        "ok": True,
        "version": version_from_wheel(wheel),
        "install_root": str(root),
        "home": str(home),
        "venv": str(venv_dir),
        "cli": str(launcher["cli"]),
        "launcher": str(launcher["launcher"]),
        "shortcuts": shortcuts,
        "pip": pip_result,
        "steps": steps,
    }
    if shortcut_warning:
        report["shortcut_warning"] = shortcut_warning
    if pull_models:
        report["models"] = _run_step(
            [str(python_exe), "-m", "cubby_library", "models", "pull", "all", "--home", str(home)],
            run,
            MODELS_TIMEOUT,
        )
        models_step = {
            "name": "models",
            "ok": bool(report["models"]["ok"]),
            "detail": str(report["models"].get("error", "")),
        }
        steps.append(models_step)
    if start:
        report["start"] = _run_step(
            [str(python_exe), "-m", "cubby_library", "start", "--home", str(home), "--json"], run, 60
        )
        start_step = {
            "name": "start",
            "ok": bool(report["start"]["ok"]),
            "detail": str(report["start"].get("error", "")),
        }
        steps.append(start_step)
    return report


def _format_lines(report: dict[str, Any]) -> list[str]:
    if "python" in report and "version" not in report:
        version_ok = "可用" if report["python"]["ok"] else "版本过低"
        installed = "是" if report["installed"] else "否"
        lines = [
            "检测通过，可以开始安装" if report.get("ok") else "检测未通过，无法开始安装",
            f"Python：{report['python']['version']}（{version_ok}）",
            f"安装套件：{report['wheel'] or '未找到 wheel'}",
            f"安装目录：{report['install_root']}（已安装：{installed}）",
        ]
        if not report["python"]["ok"]:
            lines.append(f"提示：{report['python']['install_hint']}")
        elif report["wheel"] is None:
            lines.append("提示：未找到 wheel 安装包，确认安装套件已完整解压")
        return lines
    if not report.get("ok"):
        lines = [f"失败：{report.get('error', '未知错误')}"]
        if report.get("hint"):
            lines.append(f"提示：{report['hint']}")
        return lines
    lines = [
        f"Cubby 已安装（版本 {report['version']}）",
        f"安装目录：{report['install_root']}",
        f"运行数据：{report['home']}",
        f"命令入口：{report['cli']}",
        f"桌面入口：{report['launcher']}",
    ]
    if report.get("shortcuts"):
        lines.append("快捷方式：" + "；".join(report["shortcuts"]))
    if report.get("shortcut_warning"):
        lines.append(f"快捷方式创建失败：{report['shortcut_warning']}")
    for key, label in (("models", "模型拉取"), ("start", "启动服务")):
        if key in report:
            ok = bool(report[key].get("ok"))
            lines.append(f"{label}：{'成功' if ok else '失败（不影响安装，可稍后重试）'}")
    return lines


def _print_report(report: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, ensure_ascii=False))
        return
    for line in _format_lines(report):
        print(line)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Cubby 轻量 Agent 安装脚本")
    parser.add_argument("--check", action="store_true", help="只检测环境与安装套件，不做任何修改")
    parser.add_argument("--json", action="store_true", help="输出 JSON 报告")
    parser.add_argument("--install-root", default=None, help="安装根目录（默认按平台的每用户目录）")
    parser.add_argument("--wheel", default=None, help="指定 wheel 路径（默认使用安装套件目录内的 wheel）")
    parser.add_argument("--index-url", default=None, help="指定 pip 镜像源（默认先官方源、失败回退清华镜像）")
    parser.add_argument("--no-shortcuts", action="store_true", help="不创建桌面与开始菜单快捷方式")
    parser.add_argument("--pull-models", action="store_true", help="安装后尝试拉取 ONNX 模型（失败不阻塞）")
    parser.add_argument("--start", action="store_true", help="安装后启动桌面窗口服务")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    kit_dir = Path(__file__).resolve().parent
    root = Path(args.install_root).expanduser() if args.install_root else default_install_root()
    if args.check:
        report = detect_environment(root, kit_dir, python_version=tuple(sys.version_info[:3]))
        _print_report(report, args.json)
        return 0 if report["ok"] else 1
    wheel = Path(args.wheel).expanduser() if args.wheel else find_wheel(kit_dir)
    if wheel is None:
        report: dict[str, Any] = {
            "ok": False,
            "error": "未找到 wheel 安装包",
            "hint": "确认安装套件已完整解压，或用 --wheel 指定 wheel 路径",
        }
        _print_report(report, args.json)
        return 1
    report = install_kit(
        root,
        wheel,
        index_url=args.index_url,
        create_shortcuts=not args.no_shortcuts,
        pull_models=args.pull_models,
        start=args.start,
    )
    _print_report(report, args.json)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
