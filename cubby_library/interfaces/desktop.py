"""桌面应用模式：后台起本机服务并用 Edge/Chrome 应用窗口显示 Web UI，关闭窗口即停止服务（docs/04 §3）。"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from cubby_library.config import Config, load_config
from cubby_library.errors import CubbyError
from cubby_library.interfaces import cli
from cubby_library.interfaces.cli import start_main_server
from cubby_library.interfaces.context import AppContext, build_context
from cubby_library.interfaces.file_channel import create_file_app
from cubby_library.interfaces.rest.app import create_app
from cubby_library.interfaces.server_runtime import ServerModeController, ServerRuntime
from cubby_library.runtime import ensure_home, resolve_home

APP_TITLE = "Cubby"
WINDOW_OPEN_TIMEOUT = 20.0


def is_cubby_running(port: int, timeout: float = 0.6) -> bool:
    """探测本机同端口是否已有 Cubby 主服务在运行。"""
    url = f"http://127.0.0.1:{port}/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload: object = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get("service") == "cubby"


def _windows_browser_candidates(env: Mapping[str, str]) -> list[Path]:
    bases = [Path(env[key]) for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA") if env.get(key)]
    candidates: list[Path] = []
    for base in bases:
        candidates.append(base / "Microsoft" / "Edge" / "Application" / "msedge.exe")
        candidates.append(base / "Google" / "Chrome" / "Application" / "chrome.exe")
    return candidates


def _mac_browser_candidates(env: Mapping[str, str]) -> list[Path]:
    bases = [Path("/Applications")]
    home = env.get("HOME")
    if home:
        bases.append(Path(home) / "Applications")
    relative = (
        Path("Google Chrome.app") / "Contents" / "MacOS" / "Google Chrome",
        Path("Microsoft Edge.app") / "Contents" / "MacOS" / "Microsoft Edge",
    )
    return [base / item for item in relative for base in bases]


def browser_candidates(platform: str, env: Mapping[str, str] | None = None) -> list[Path]:
    """按平台返回可用的 Edge/Chrome 可执行文件候选路径（按优先顺序）。"""
    effective_env = os.environ if env is None else env
    if platform == "win32":
        return _windows_browser_candidates(effective_env)
    if platform == "darwin":
        return _mac_browser_candidates(effective_env)
    return []


def find_browser(
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    exists: Callable[[Path], bool] | None = None,
) -> Path | None:
    """查找本机可用浏览器：Windows 优先 Edge，macOS 优先 Chrome。"""
    effective_platform = platform or ("win32" if os.name == "nt" else sys.platform)
    checker = exists if exists is not None else (lambda path: path.is_file())
    for candidate in browser_candidates(effective_platform, env):
        if checker(candidate):
            return candidate
    return None


def browser_args(browser: Path, url: str, profile_dir: Path) -> list[str]:
    """构造 Edge/Chrome 应用窗口参数：独立 profile，关闭最后一个窗口即退出进程。"""
    return [
        str(browser),
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-mode",
        "--disable-features=msEdgeStartupBoost",
        "--window-size=1360,900",
    ]


def launch_browser(browser: Path, url: str, profile_dir: Path) -> subprocess.Popen[bytes]:
    """以应用窗口模式启动浏览器并返回进程句柄；进程退出即代表窗口已关闭。"""
    profile_dir.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    proc: subprocess.Popen[bytes] = subprocess.Popen(browser_args(browser, url, profile_dir), **kwargs)
    return proc


def _require_win32_attr(name: str) -> Any:
    """取 Windows 专属的 ctypes 成员；非 Windows 平台给出明确错误。"""
    value = getattr(ctypes, name, None)
    if value is None:
        raise OSError("当前平台不支持 Windows 窗口跟踪")
    return value


def _user32() -> Any:
    """延迟加载 user32 并声明参数类型（64 位窗口句柄必须按指针传递），避免非 Windows 平台导入失败。"""
    win_dll = _require_win32_attr("WinDLL")
    user32 = win_dll("user32", use_last_error=True)
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_int
    user32.IsWindow.argtypes = [ctypes.c_void_p]
    user32.IsWindow.restype = ctypes.c_int
    user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.EnumWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.EnumWindows.restype = ctypes.c_int
    return user32


def _enum_visible_windows(visit: Callable[[int], bool]) -> None:
    """枚举当前可见的顶层窗口；visit 返回 False 时提前停止（仅 Windows 调用）。"""
    user32 = _user32()

    def _callback(hwnd: int, _lparam: int) -> int:
        if not user32.IsWindowVisible(hwnd):
            return 1
        return 1 if visit(int(hwnd)) else 0

    winfunctype = _require_win32_attr("WINFUNCTYPE")
    callback = winfunctype(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(_callback)
    user32.EnumWindows(callback, 0)


def snapshot_windows() -> set[int]:
    """记录当前可见顶层窗口句柄，用于区分本次新开的应用窗口与用户已有窗口。"""
    if os.name != "nt":
        return set()
    handles: set[int] = set()

    def _collect(hwnd: int) -> bool:
        handles.add(hwnd)
        return True

    _enum_visible_windows(_collect)
    return handles


def _window_title(hwnd: int) -> str:
    user32 = _user32()
    length = int(user32.GetWindowTextLengthW(hwnd))
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, ctypes.cast(buffer, ctypes.c_void_p), length + 1)
    return str(buffer.value)


def _window_class(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    _user32().GetClassNameW(hwnd, ctypes.cast(buffer, ctypes.c_void_p), 256)
    return str(buffer.value)


def _find_new_window(title: str, existing: set[int]) -> int | None:
    """查找标题匹配且不在启动前快照里的浏览器应用窗口。"""
    found: list[int] = []

    def _match(hwnd: int) -> bool:
        if hwnd in existing:
            return True
        if _window_title(hwnd) == title and _window_class(hwnd) == "Chrome_WidgetWin_1":
            found.append(hwnd)
            return False
        return True

    _enum_visible_windows(_match)
    return found[0] if found else None


def _wait_new_window(title: str, existing: set[int], timeout: float) -> int | None:
    """等待标题匹配且不在启动前快照里的浏览器应用窗口出现。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hwnd = _find_new_window(title, existing)
        if hwnd is not None:
            return hwnd
        time.sleep(0.2)
    return None


def _wait_windows_window(existing_windows: set[int]) -> None:
    """等待本次新开的应用窗口关闭；最小化时窗口句柄仍存在，持续等待。"""
    hwnd = _wait_new_window(APP_TITLE, existing_windows, timeout=WINDOW_OPEN_TIMEOUT)
    if hwnd is None:
        raise OSError("桌面窗口未能打开")
    while bool(_user32().IsWindow(hwnd)):
        time.sleep(0.25)


def wait_browser_window(browser_process: subprocess.Popen[bytes], existing_windows: set[int]) -> None:
    """等待应用窗口关闭：Windows 上浏览器引导进程会提前退出，因此按新建窗口句柄跟踪。"""
    if os.name != "nt":
        browser_process.wait()
        return
    _wait_windows_window(existing_windows)


def show_message(title: str, message: str, *, error: bool = False) -> None:
    """无控制台时用系统消息框提示；图形环境不可用时退回 stderr。"""
    try:
        import tkinter
        from tkinter import messagebox

        root = tkinter.Tk()
        root.withdraw()
        if error:
            messagebox.showerror(title, message, parent=root)
        else:
            messagebox.showinfo(title, message, parent=root)
        root.destroy()
    except Exception:  # 仅兜底提示通道：图形环境不可用时退回 stderr，不阻断退出
        print(f"{title}：{message}", file=sys.stderr)


def _error_text(exc: CubbyError) -> str:
    hint = f"（{exc.hint}）" if exc.hint else ""
    return f"{exc.message}{hint}"


def _ensure_standard_streams() -> None:
    """无控制台的 pythonw 下 sys.stdout/sys.stderr 为 None，补齐到 devnull 以免 uvicorn 日志初始化失败。"""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115 随进程生命周期常驻


def _serve_args(args: argparse.Namespace) -> argparse.Namespace:
    """复用 serve 的参数覆盖逻辑；桌面模式由应用窗口承载界面，不自动打开外部浏览器。"""
    return argparse.Namespace(host=args.host, port=args.port, file_port=args.file_port, no_browser=True)


def _run_session(context: AppContext, effective: Config, browser: Path) -> int:
    proc: subprocess.Popen[bytes] | None = None
    controller = ServerModeController(
        home=context.home,
        host=effective.server.host,
        port=effective.server.port,
        file_port=effective.server.file_port,
        public_host=effective.server.public_host,
    )
    runtime: ServerRuntime | None = None
    try:
        file_app = create_file_app(context=context)
        main_app = create_app(context=context, mode_controller=controller)
        runtime = ServerRuntime(
            main_app=main_app,
            file_app=file_app,
            host=effective.server.host,
            port=effective.server.port,
            file_port=effective.server.file_port,
            start_main=start_main_server,
            start_file=cli.start_file_server,
        )
        controller.attach(runtime.rebind)
        runtime.start()
        host_secret = context.token_service.ensure_host_token().secret
        url = cli.host_login_url(cli._browser_url(effective.server.host, effective.server.port), host_secret)
        existing_windows = snapshot_windows()
        proc = launch_browser(browser, url, context.home / "data" / "desktop-profile")
        wait_browser_window(proc, existing_windows)
        return 0
    except CubbyError as exc:
        show_message(APP_TITLE, f"启动失败：{_error_text(exc)}", error=True)
        return 1
    except OSError as exc:
        show_message(APP_TITLE, f"启动桌面窗口失败：{exc}", error=True)
        return 1
    except KeyboardInterrupt:
        if proc is not None:
            proc.terminate()
        return 130
    except Exception as exc:  # 兜底未预期异常：无控制台时也要让用户看到提示，而不是静默退出
        show_message(APP_TITLE, f"启动失败：{exc}", error=True)
        return 1
    finally:
        if runtime is not None:
            runtime.stop()


def pythonw_executable() -> Path | None:
    """返回同目录的 Windows GUI 解释器 pythonw；非 Windows 或当前已是 pythonw 时返回 None。"""
    if os.name != "nt":
        return None
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        return None
    candidate = executable.with_name("pythonw.exe")
    return candidate if candidate.is_file() else None


def relay_desktop_to_pythonw(args: argparse.Namespace) -> bool:
    """Windows 上由终端 entry point 转交 pythonw 无控制台运行桌面应用；已转交返回 True。"""
    pythonw = pythonw_executable()
    if pythonw is None:
        return False
    argv = [str(pythonw), "-m", "cubby_library", "desktop"]
    for flag, attr in (("--home", "home"), ("--host", "host"), ("--port", "port"), ("--file-port", "file_port")):
        value: object = getattr(args, attr, None)
        if value is not None:
            argv.extend([flag, str(value)])
    kwargs: dict[str, Any] = {"creationflags": int(getattr(subprocess, "CREATE_NO_WINDOW", 0))}
    subprocess.Popen(argv, **kwargs)
    return True


def run_desktop(args: argparse.Namespace) -> int:
    """`cubby desktop`：桌面应用模式入口，关闭应用窗口即停止本机服务。"""
    _ensure_standard_streams()
    try:
        home = resolve_home(args.home)
        ensure_home(home)
        config = load_config(home)
        effective = cli.apply_cli_overrides(config, _serve_args(args))
    except CubbyError as exc:
        show_message(APP_TITLE, f"启动失败：{_error_text(exc)}", error=True)
        return 1
    if is_cubby_running(effective.server.port):
        show_message(APP_TITLE, "Cubby 已在运行，无需重复启动。")
        return 0
    browser = find_browser()
    if browser is None:
        message = "未找到可用的 Microsoft Edge 或 Google Chrome，无法打开桌面窗口。请安装后重试。"
        show_message(APP_TITLE, message, error=True)
        return 1
    try:
        context = build_context(home, effective)
    except CubbyError as exc:
        show_message(APP_TITLE, f"启动失败：{_error_text(exc)}", error=True)
        return 1
    try:
        return _run_session(context, effective, browser)
    finally:
        context.close()


def _gui_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cubbyw", add_help=False)
    parser.add_argument("--home", default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--file-port", dest="file_port", type=int, default=None)
    return parser


def gui_main(argv: Sequence[str] | None = None) -> int:
    """无控制台桌面入口（Windows `cubbyw.exe` 由 GUI 子系统启动，不弹黑窗）。"""
    _ensure_standard_streams()
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "desktop":
        raw = raw[1:]
    if any(item in ("-h", "--help") for item in raw):
        help_text = (
            "cubbyw 用于无控制台启动桌面应用。\n"
            "用法：cubbyw [--home 目录] [--host 地址] [--port 端口] [--file-port 端口]\n"
            "其他命令请使用 cubby。"
        )
        show_message(APP_TITLE, help_text)
        return 0
    try:
        args = _gui_parser().parse_args(raw)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        if code != 0:
            show_message(APP_TITLE, "启动参数无效。支持：--home、--host、--port、--file-port。", error=True)
        return code
    return run_desktop(args)
