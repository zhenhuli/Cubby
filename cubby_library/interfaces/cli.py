"""Cubby 命令行入口：当前提供 `serve`（主服务 8765 + 文件通道 8766）。"""

from __future__ import annotations

import argparse
import dataclasses
import sys
import threading
import time
from collections.abc import Sequence

import uvicorn
from starlette.applications import Starlette

from cubby_library.config import Config, load_config
from cubby_library.errors import CubbyError
from cubby_library.interfaces.context import build_context
from cubby_library.interfaces.file_channel import create_file_app
from cubby_library.interfaces.rest.app import create_app
from cubby_library.runtime import ensure_home, resolve_home


class FileServerHandle:
    """后台文件通道服务器句柄，支持优雅停止。"""

    def __init__(self, server: uvicorn.Server, thread: threading.Thread) -> None:
        self._server = server
        self._thread = thread

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)


def build_parser() -> argparse.ArgumentParser:
    """构建顶层命令解析器。"""
    parser = argparse.ArgumentParser(prog="cubby", description="Cubby 素材小屋")
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve = subparsers.add_parser("serve", help="启动 Cubby 服务")
    serve.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")
    serve.add_argument("--host", default=None, help="监听地址（默认读取配置）")
    serve.add_argument("--port", type=int, default=None, help="主服务端口（默认读取配置）")
    serve.add_argument("--file-port", dest="file_port", type=int, default=None, help="文件通道端口（默认读取配置）")
    serve.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    return parser


def apply_cli_overrides(config: Config, args: argparse.Namespace) -> Config:
    """CLI 参数优先于配置与环境变量，并校验端口范围与冲突。"""
    raw_host = args.host.strip() if isinstance(args.host, str) else ""
    host = raw_host or config.server.host
    port = config.server.port if args.port is None else int(args.port)
    file_port = config.server.file_port if args.file_port is None else int(args.file_port)
    for name, value in (("--port", port), ("--file-port", file_port)):
        if not 1 <= value <= 65535:
            raise CubbyError("CONFIG_ERROR", f"{name} 必须在 1–65535 之间", hint="使用有效端口")
    if port == file_port:
        raise CubbyError("CONFIG_ERROR", "主端口与文件端口不能相同", hint="分别设置 --port 与 --file-port")
    open_browser = bool(config.server.open_browser and not bool(args.no_browser))
    server = dataclasses.replace(config.server, host=host, port=port, file_port=file_port, open_browser=open_browser)
    return dataclasses.replace(config, server=server)


def start_file_server(app: Starlette, host: str, port: int) -> FileServerHandle:
    """在后台线程启动文件通道（关闭访问日志，避免签名令牌进入日志）。"""
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, access_log=False))
    thread = threading.Thread(target=server.run, name="cubby-file-channel", daemon=True)
    thread.start()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not server.started and thread.is_alive():
        time.sleep(0.02)
    if not server.started:
        server.should_exit = True
        thread.join(timeout=1)
        raise CubbyError("RUNTIME_UNAVAILABLE", "文件通道启动失败", hint="检查文件端口是否被占用")
    return FileServerHandle(server, thread)


def run_main_server(app: Starlette, host: str, port: int) -> None:
    """在主线程运行主服务（便于接收 Ctrl+C 并优雅退出）。"""
    uvicorn.run(app, host=host, port=port)


def _print_startup(host: str, port: int, file_port: int) -> None:
    if host in {"0.0.0.0", "::"}:
        print(f"主服务：本机 http://127.0.0.1:{port}/（局域网请使用本机 IP）", flush=True)
        print(f"文件通道：本机 http://127.0.0.1:{file_port}（健康检查 /health）", flush=True)
        return
    print(f"主服务：http://{host}:{port}/", flush=True)
    print(f"文件通道：http://{host}:{file_port}（健康检查 /health）", flush=True)


def run_serve(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    ensure_home(home)
    config = load_config(home)
    effective = apply_cli_overrides(config, args)
    context = build_context(home, effective)
    main_app = create_app(context=context)
    file_app = create_file_app(context=context)
    handle = start_file_server(file_app, effective.server.host, effective.server.file_port)
    _print_startup(effective.server.host, effective.server.port, effective.server.file_port)
    try:
        run_main_server(main_app, effective.server.host, effective.server.port)
    finally:
        handle.stop()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """命令行主入口；返回退出码。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            return run_serve(args)
    except CubbyError as exc:
        hint = f"（{exc.hint}）" if exc.hint else ""
        print(f"启动失败：{exc.message}{hint}", file=sys.stderr)
        return 1
    return 1
