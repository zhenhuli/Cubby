"""Cubby 命令行入口：serve / desktop / start / stop / status / restart / mode / upload / download / doctor / models。"""

from __future__ import annotations

import argparse
import dataclasses
import sys
import threading
import webbrowser
from collections.abc import Sequence

from cubby_library.config import Config, load_config
from cubby_library.errors import CubbyError
from cubby_library.interfaces import cli_control
from cubby_library.interfaces.cli_doctor import run_doctor
from cubby_library.interfaces.cli_models import run_models_pull
from cubby_library.interfaces.cli_remote import run_download, run_upload
from cubby_library.interfaces.server_control import lan_ipv4_addresses
from cubby_library.interfaces.server_runtime import run_foreground
from cubby_library.runtime import ensure_home, resolve_home


def build_parser() -> argparse.ArgumentParser:
    """构建顶层命令解析器。"""
    parser = argparse.ArgumentParser(prog="cubby", description="Cubby：本机 / 局域网小型全能素材库")
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve = subparsers.add_parser("serve", help="启动 Cubby 服务")
    serve.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")
    serve.add_argument("--host", default=None, help="监听地址（默认读取配置）")
    serve.add_argument("--port", type=int, default=None, help="主服务端口（默认读取配置）")
    serve.add_argument("--file-port", dest="file_port", type=int, default=None, help="文件通道端口（默认读取配置）")
    serve.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    desktop = subparsers.add_parser("desktop", help="桌面应用模式：打开应用窗口，关闭窗口即停止服务")
    desktop.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")
    desktop.add_argument("--host", default=None, help="监听地址（默认读取配置）")
    desktop.add_argument("--port", type=int, default=None, help="主服务端口（默认读取配置）")
    desktop.add_argument("--file-port", dest="file_port", type=int, default=None, help="文件通道端口（默认读取配置）")
    _add_control_parsers(subparsers)
    _add_upload_parser(subparsers)
    _add_download_parser(subparsers)
    doctor = subparsers.add_parser("doctor", help="自检运行环境并输出中文清单")
    doctor.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")
    doctor.add_argument("--json", action="store_true", help="输出 JSON 自检结果")
    _add_models_parser(subparsers)
    return parser


def _add_control_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册 Agent 启停与服务模式切换子命令（docs/04 §3）。"""
    start = subparsers.add_parser("start", help="后台启动桌面窗口服务并等待就绪")
    start.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")
    start.add_argument(
        "--mode", choices=["local", "lan"], default=None, help="启动前设置模式：local 仅本机 / lan 局域网"
    )
    start.add_argument("--port", type=int, default=None, help="主服务端口（默认读取配置）")
    start.add_argument("--file-port", dest="file_port", type=int, default=None, help="文件通道端口（默认读取配置）")
    start.add_argument("--timeout", type=float, default=30.0, help="等待服务就绪的秒数")
    start.add_argument("--json", action="store_true", help="输出 JSON")
    stop = subparsers.add_parser("stop", help="优雅停止正在运行的 Cubby 服务")
    stop.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")
    stop.add_argument("--timeout", type=float, default=15.0, help="等待服务停止的秒数")
    stop.add_argument("--json", action="store_true", help="输出 JSON")
    status = subparsers.add_parser("status", help="查看 Cubby 服务运行状态")
    status.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")
    status.add_argument("--json", action="store_true", help="输出 JSON")
    restart = subparsers.add_parser("restart", help="重启 Cubby 服务（可同时切换模式）")
    restart.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")
    restart.add_argument("--mode", choices=["local", "lan"], default=None, help="重启后模式：local 仅本机 / lan 局域网")
    restart.add_argument("--port", type=int, default=None, help="主服务端口（默认读取配置）")
    restart.add_argument("--file-port", dest="file_port", type=int, default=None, help="文件通道端口（默认读取配置）")
    restart.add_argument("--timeout", type=float, default=30.0, help="等待服务就绪的秒数")
    restart.add_argument("--json", action="store_true", help="输出 JSON")
    mode = subparsers.add_parser("mode", help="切换本机/局域网模式（运行中则原地重启，窗口保持打开）")
    mode.add_argument("target_mode", choices=["local", "lan"], help="local 仅本机 / lan 局域网")
    mode.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")
    mode.add_argument("--timeout", type=float, default=15.0, help="等待模式切换生效的秒数")
    mode.add_argument("--json", action="store_true", help="输出 JSON")


def _add_models_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    models = subparsers.add_parser("models", help="模型管理")
    models_sub = models.add_subparsers(dest="models_command", required=True)
    pull = models_sub.add_parser("pull", help="拉取文本/图像 ONNX 模型")
    pull.add_argument("target", nargs="?", choices=["text", "image", "all"], default="all")
    pull.add_argument("--from", dest="from_dir", default=None, help="从本地齐备模型目录复制")
    pull.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")


def _add_upload_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    upload = subparsers.add_parser("upload", help="上传并入库一个素材")
    upload.add_argument("file", help="待上传文件")
    upload.add_argument("--media-type", dest="media_type", choices=["image", "video", "audio"], default=None)
    upload.add_argument("--preview", default=None, help="视频必传封面图 / 音频可选封面图")
    upload.add_argument("--proxy", default=None, help="可选浏览器可播代理文件")
    upload.add_argument("--caption", required=True, help="一句话标题（2–120 字）")
    upload.add_argument("--description", required=True, help="描述（20–4000 字）")
    upload.add_argument("--tags", required=True, help="逗号分隔标签（必填）")
    upload.add_argument("--extra-keywords", dest="extra_keywords", default="", help="逗号分隔补充关键词")
    upload.add_argument("--attributes", action="append", default=[], help="k=v，可重复")
    upload.add_argument("--category", default=None, help="视频 clip/raw；音频 bgm/voice/sfx")
    upload.add_argument("--transcript-file", dest="transcript_file", default=None, help="逐字稿文本文件")
    upload.add_argument("--duration", type=float, default=None, help="时长秒（视频/音频必传）")
    upload.add_argument("--width", type=int, default=None, help="宽像素（视频必传）")
    upload.add_argument("--height", type=int, default=None, help="高像素（视频必传）")
    upload.add_argument("--batch-id", dest="batch_id", default=None, help="同批入库分组 ID")
    upload.add_argument("--json", action="store_true", help="输出原始 JSON 响应")
    upload.add_argument("--server", default=None, help="主服务地址（默认本机配置端口）")
    upload.add_argument("--token", default=None, help="访问令牌（局域网远程调用需要）")
    upload.add_argument("--home", default=None, help="运行根目录（读取默认配置）")


def _add_download_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    download = subparsers.add_parser("download", help="下载资产文件")
    download.add_argument("asset_id", help="资产 ID")
    download.add_argument("-o", "--output", default=None, help="目标文件路径")
    download.add_argument("--variant", choices=["original", "preview", "proxy"], default="original")
    download.add_argument("--force", action="store_true", help="目标文件已存在时覆盖")
    download.add_argument("--json", action="store_true", help="输出 JSON 响应")
    download.add_argument("--server", default=None, help="主服务地址（默认本机配置端口）")
    download.add_argument("--token", default=None, help="访问令牌（局域网远程调用需要）")
    download.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")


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


def _browser_url(host: str, port: int) -> str:
    target = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    if ":" in target and not target.startswith("["):
        target = f"[{target}]"
    return f"http://{target}:{port}/"


def _lan_addresses() -> list[str]:
    """列出本机可用于局域网访问的 IPv4 地址（失败时返回空列表）。"""
    return lan_ipv4_addresses()


def _schedule_browser(url: str, delay: float = 0.8) -> threading.Timer:
    timer = threading.Timer(delay, lambda: webbrowser.open(url))
    timer.daemon = True
    timer.start()
    return timer


def _maybe_open_browser(effective: Config) -> threading.Timer | None:
    if not effective.server.open_browser or not sys.stdout.isatty():
        return None
    return _schedule_browser(_browser_url(effective.server.host, effective.server.port))


def _print_startup(host: str, port: int, file_port: int, public_host: str | None = None) -> None:
    url = _browser_url(host, port)
    if host in {"0.0.0.0", "::"}:
        addresses = _lan_addresses()
        print(f"主服务：本机 {url}（Web UI / REST / MCP）", flush=True)
        for ip in addresses:
            print(f"局域网访问：http://{ip}:{port}/", flush=True)
        if public_host:
            print(f"公开访问：http://{public_host.strip().rstrip('/')}/", flush=True)
        if not addresses and not public_host:
            print("局域网访问：请使用本机局域网 IP 访问", flush=True)
        print(f"文件通道：本机 http://127.0.0.1:{file_port}（健康检查 /health）", flush=True)
        print(f"MCP 端点：{url}mcp", flush=True)
        return
    print(f"主服务：{url}（Web UI / REST / MCP）", flush=True)
    print(f"文件通道：http://{host}:{file_port}（健康检查 /health）", flush=True)
    print(f"MCP 端点：{url}mcp", flush=True)


def run_serve(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    ensure_home(home)
    config = load_config(home)
    effective = apply_cli_overrides(config, args)
    opened: list[bool] = []

    def _on_ready(current: Config) -> None:
        _print_startup(current.server.host, current.server.port, current.server.file_port, current.server.public_host)
        if not opened:
            opened.append(True)
            _maybe_open_browser(current)

    return run_foreground(home, effective, on_ready=_on_ready)


def _dispatch(args: argparse.Namespace) -> int:
    """按子命令分发到对应处理函数。"""
    handlers = {
        "serve": run_serve,
        "start": cli_control.run_start,
        "stop": cli_control.run_stop,
        "status": cli_control.run_status,
        "restart": cli_control.run_restart,
        "mode": cli_control.run_mode,
        "upload": run_upload,
        "download": run_download,
        "doctor": run_doctor,
        "models": run_models_pull,
    }
    if args.command == "desktop":
        from cubby_library.interfaces.desktop import run_desktop

        return run_desktop(args)
    return handlers[args.command](args)


def main(argv: Sequence[str] | None = None) -> int:
    """命令行主入口；返回退出码。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _dispatch(args)
    except CubbyError as exc:
        hint = f"（{exc.hint}）" if exc.hint else ""
        label = "启动失败" if args.command in {"serve", "start", "restart"} else "错误"
        print(f"{label}：{exc.message}{hint}", file=sys.stderr)
        return 1
