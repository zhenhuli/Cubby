"""Agent 友好的服务启停命令：start / stop / status / restart / mode（docs/04 §3）。"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from cubby_library.config import host_for_mode, load_config, mode_for_host, set_server_host
from cubby_library.errors import CubbyError
from cubby_library.interfaces.instance import probe_health, read_instance
from cubby_library.interfaces.server_control import lan_ipv4_addresses
from cubby_library.runtime import ensure_home, resolve_home


def _mode_text(mode: object) -> str:
    return "局域网" if mode == "lan" else "仅本机"


def _address_lines(status: dict[str, Any]) -> list[str]:
    lan_urls = status.get("lan_urls") or []
    if status.get("mode") == "lan":
        if lan_urls:
            return [f"局域网访问：{url}" for url in lan_urls]
        return ["局域网访问：未检测到局域网 IPv4 地址，请检查网络连接"]
    return ["访问范围：仅本机"]


def _emit(payload: dict[str, Any], as_json: bool, lines: list[str]) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False))
        return
    for line in lines:
        print(line)


def collect_status(home: Path) -> dict[str, Any]:
    """汇总落盘实例与健康探测，得到对 Agent 友好的状态对象。"""
    config = load_config(home)
    record = read_instance(home)
    if record is not None and probe_health(record.port):
        mode = mode_for_host(record.host)
        port = record.port
        lan_urls = [f"http://{ip}:{port}/" for ip in lan_ipv4_addresses()] if mode == "lan" else []
        return {
            "running": True,
            "mode": mode,
            "host": record.host,
            "port": port,
            "file_port": record.file_port,
            "local_url": f"http://127.0.0.1:{port}/",
            "lan_urls": lan_urls,
            "mcp_local_url": f"http://127.0.0.1:{port}/mcp",
            "pid": record.pid,
            "started_at": record.started_at,
            "home": str(home),
        }
    port = config.server.port
    return {
        "running": False,
        "mode": mode_for_host(config.server.host),
        "host": config.server.host,
        "port": port,
        "file_port": config.server.file_port,
        "local_url": f"http://127.0.0.1:{port}/",
        "lan_urls": [],
        "mcp_local_url": f"http://127.0.0.1:{port}/mcp",
        "pid": None,
        "started_at": None,
        "home": str(home),
    }


def _http_error(exc: urllib.error.HTTPError) -> CubbyError:
    try:
        body: object = json.loads(exc.read().decode("utf-8"))
    except (OSError, ValueError):
        body = None
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        return CubbyError(
            str(error.get("code") or "RUNTIME_UNAVAILABLE"),
            str(error.get("message") or "请求失败"),
            hint=str(error.get("hint") or ""),
        )
    return CubbyError("RUNTIME_UNAVAILABLE", f"请求失败（HTTP {int(exc.code)}）", hint="稍后重试")


def _request_json(
    method: str, url: str, payload: dict[str, Any] | None = None, timeout: float = 10.0
) -> dict[str, Any]:
    """向本机服务发送 JSON 请求并解析响应；网络或业务错误统一转为 CubbyError。"""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise _http_error(exc) from exc
    except (OSError, ValueError) as exc:
        raise CubbyError("RUNTIME_UNAVAILABLE", "无法连接 Cubby 服务", hint="确认服务是否在运行：cubby status") from exc
    try:
        parsed: object = json.loads(raw)
    except ValueError as exc:
        raise CubbyError("RUNTIME_UNAVAILABLE", "服务返回了无法解析的响应", hint="确认访问的是 Cubby 服务") from exc
    return parsed if isinstance(parsed, dict) else {}


def _post_mode(port: int, mode: str) -> dict[str, Any]:
    return _request_json("POST", f"http://127.0.0.1:{port}/api/server/mode", {"mode": mode})


def _post_shutdown(port: int) -> dict[str, Any]:
    return _request_json("POST", f"http://127.0.0.1:{port}/api/server/shutdown", {}, timeout=5.0)


def _wait_mode(home: Path, mode: str, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = collect_status(home)
        if status["running"] and status["mode"] == mode:
            return status
        time.sleep(0.2)
    raise CubbyError("RUNTIME_UNAVAILABLE", "等待模式切换生效超时", hint="稍后运行 cubby status 检查")


def _wait_stopped(port: int, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not probe_health(port):
            return
        time.sleep(0.1)
    raise CubbyError("RUNTIME_UNAVAILABLE", "停止服务超时", hint="关闭 WebUI 窗口或手动结束进程")


def _background_python() -> str:
    """Windows 优先用 pythonw.exe 启动分离进程，避免弹出控制台窗口。"""
    exe = Path(sys.executable)
    if os.name == "nt":
        windowed = exe.with_name("pythonw.exe")
        if windowed.is_file():
            return str(windowed)
    return str(exe)


def spawn_desktop(home: Path, *, port: int | None = None, file_port: int | None = None) -> subprocess.Popen[bytes]:
    """以分离进程启动桌面窗口模式（关闭窗口即停止服务），立即返回进程句柄。"""
    cmd = [_background_python(), "-m", "cubby_library", "desktop", "--home", str(home)]
    if port is not None:
        cmd += ["--port", str(port)]
    if file_port is not None:
        cmd += ["--file-port", str(file_port)]
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "cwd": str(home),
    }
    if os.name == "nt":
        kwargs["creationflags"] = int(getattr(subprocess, "DETACHED_PROCESS", 0)) | int(
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def _wait_ready(home: Path, proc: subprocess.Popen[bytes] | None, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = collect_status(home)
        if status["running"]:
            return status
        if proc is not None and proc.poll() is not None:
            status = collect_status(home)
            if status["running"]:
                return status
            raise CubbyError("RUNTIME_UNAVAILABLE", "服务启动失败", hint="运行 cubby doctor 或查看 logs 目录")
        time.sleep(0.2)
    raise CubbyError("RUNTIME_UNAVAILABLE", "服务启动超时", hint="稍后运行 cubby status 检查，或查看 logs 目录")


def run_start(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    ensure_home(home)
    status = collect_status(home)
    if status["running"]:
        switched = args.mode is not None and args.mode != status["mode"]
        if switched:
            _post_mode(int(status["port"]), args.mode)
            status = _wait_mode(home, args.mode, float(args.timeout))
        status["already_running"] = True
        if switched:
            status["switched_mode"] = True
        lines = [
            f"Cubby 已在运行（模式：{_mode_text(status['mode'])}）",
            f"本机访问：{status['local_url']}",
            *_address_lines(status),
            "停止服务：cubby stop",
        ]
        _emit(status, args.json, lines)
        return 0
    if args.mode is not None:
        set_server_host(home, host_for_mode(args.mode))
    proc = spawn_desktop(home, port=args.port, file_port=args.file_port)
    status = _wait_ready(home, proc, float(args.timeout))
    status["already_running"] = False
    lines = [
        f"已启动（模式：{_mode_text(status['mode'])}）",
        f"本机访问：{status['local_url']}",
        *_address_lines(status),
        f"MCP 端点：{status['mcp_local_url']}",
        "关闭 WebUI 窗口即停止服务；也可运行 cubby stop",
    ]
    _emit(status, args.json, lines)
    return 0


def run_stop(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    ensure_home(home)
    status = collect_status(home)
    if not status["running"]:
        _emit({"stopped": False, "running": False, "home": str(home)}, args.json, ["Cubby 未在运行"])
        return 0
    port = int(status["port"])
    _post_shutdown(port)
    _wait_stopped(port, float(args.timeout))
    _emit({"stopped": True, "running": False, "home": str(home)}, args.json, ["已停止 Cubby 服务"])
    return 0


def run_status(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    status = collect_status(home)
    if args.json:
        print(json.dumps(status, ensure_ascii=False))
        return 0
    if status["running"]:
        lines = [
            f"运行中（模式：{_mode_text(status['mode'])}，监听 {status['host']}:{status['port']}）",
            f"本机访问：{status['local_url']}",
            *_address_lines(status),
            f"MCP 端点：{status['mcp_local_url']}",
            f"进程 PID：{status['pid']}，运行根：{status['home']}",
        ]
    else:
        lines = [
            f"未运行（配置模式：{_mode_text(status['mode'])}，端口 {status['port']}）",
            f"运行根：{status['home']}",
        ]
    for line in lines:
        print(line)
    return 0


def run_restart(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    ensure_home(home)
    status = collect_status(home)
    if status["running"]:
        port = int(status["port"])
        _post_shutdown(port)
        _wait_stopped(port, float(args.timeout))
    start_args = argparse.Namespace(
        home=str(home),
        mode=args.mode,
        port=args.port,
        file_port=args.file_port,
        timeout=args.timeout,
        json=args.json,
    )
    return run_start(start_args)


def run_mode(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    ensure_home(home)
    mode = str(args.target_mode)
    status = collect_status(home)
    if status["running"]:
        previous = status["mode"]
        changed = previous != mode
        if changed:
            _post_mode(int(status["port"]), mode)
            updated = _wait_mode(home, mode, float(args.timeout))
        else:
            updated = status
        updated["changed"] = changed
        updated["restarted"] = changed
        lines = [
            f"已切换到{_mode_text(mode)}（服务已原地重启，窗口保持打开）"
            if changed
            else f"已是{_mode_text(mode)}，无需切换",
            f"本机访问：{updated['local_url']}",
            *_address_lines(updated),
            f"MCP 端点：{updated['mcp_local_url']}",
        ]
        _emit(updated, args.json, lines)
        return 0
    set_server_host(home, host_for_mode(mode))
    updated = collect_status(home)
    updated["changed"] = True
    updated["restarted"] = False
    _emit(
        updated,
        args.json,
        [f"已写入配置：{_mode_text(mode)}（服务未在运行，下次启动生效）"],
    )
    return 0
