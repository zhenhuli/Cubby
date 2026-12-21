"""Cubby 命令行入口：serve / desktop / home / upload / download / backup / restore / doctor / models（docs/04 §3）。"""

from __future__ import annotations

import argparse
import dataclasses
import sys
import threading
import time
import webbrowser
from collections.abc import Sequence
from urllib.parse import quote

import uvicorn
from starlette.applications import Starlette

from cubby_library.config import Config, load_config
from cubby_library.errors import CubbyError
from cubby_library.interfaces.cli_backup import run_backup, run_restore
from cubby_library.interfaces.cli_doctor import run_doctor
from cubby_library.interfaces.cli_home import run_home_set, run_home_show
from cubby_library.interfaces.cli_models import run_models_list, run_models_pull
from cubby_library.interfaces.cli_remote import run_download, run_upload
from cubby_library.interfaces.context import build_context
from cubby_library.interfaces.file_channel import create_file_app
from cubby_library.interfaces.rest.app import create_app
from cubby_library.interfaces.server_runtime import ServerModeController, ServerRuntime, lan_addresses
from cubby_library.runtime import ensure_home, resolve_home

_HOME_HELP = "数据目录（默认使用 cubby home set 保存的目录；未设置则报错）"
_LOCAL_HOME_HELP = "数据目录（默认使用 cubby home set 保存的目录，用于读取本地配置）"


class FileServerHandle:
    """后台文件通道服务器句柄，支持优雅停止。"""

    def __init__(self, server: uvicorn.Server, thread: threading.Thread) -> None:
        self._server = server
        self._thread = thread

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)


class MainServerHandle:
    """后台运行的主服务句柄，支持优雅停止。"""

    def __init__(self, server: uvicorn.Server, thread: threading.Thread) -> None:
        self._server = server
        self._thread = thread

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)


def build_parser() -> argparse.ArgumentParser:
    """构建顶层命令解析器。"""
    parser = argparse.ArgumentParser(prog="cubby", description="Cubby：本机 / 局域网小型全能素材库")
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve = subparsers.add_parser("serve", help="启动 Cubby 服务")
    serve.add_argument("--home", default=None, help=_HOME_HELP)
    serve.add_argument("--host", default=None, help="监听地址（默认读取配置）")
    serve.add_argument("--port", type=int, default=None, help="主服务端口（默认读取配置）")
    serve.add_argument("--file-port", dest="file_port", type=int, default=None, help="文件通道端口（默认读取配置）")
    serve.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    desktop = subparsers.add_parser("desktop", help="桌面应用模式：打开应用窗口，关闭窗口即停止服务")
    desktop.add_argument("--home", default=None, help=_HOME_HELP)
    desktop.add_argument("--host", default=None, help="监听地址（默认读取配置）")
    desktop.add_argument("--port", type=int, default=None, help="主服务端口（默认读取配置）")
    desktop.add_argument("--file-port", dest="file_port", type=int, default=None, help="文件通道端口（默认读取配置）")
    _add_home_parser(subparsers)
    _add_upload_parser(subparsers)
    _add_download_parser(subparsers)
    _add_backup_parser(subparsers)
    doctor = subparsers.add_parser("doctor", help="自检运行环境并输出中文清单")
    doctor.add_argument("--home", default=None, help=_HOME_HELP)
    doctor.add_argument("--json", action="store_true", help="输出 JSON 自检结果")
    _add_models_parser(subparsers)
    return parser


def _add_home_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    home = subparsers.add_parser("home", help="数据目录管理")
    home_sub = home.add_subparsers(dest="home_command", required=True)
    set_parser = home_sub.add_parser("set", help="设置并持久保存数据目录")
    set_parser.add_argument("path", help="数据目录路径（请先询问用户希望保存在哪里）")
    show_parser = home_sub.add_parser("show", help="显示当前生效的数据目录")
    show_parser.add_argument("--home", default=None, help="临时查看指定数据目录，不修改已保存设置")
    show_parser.add_argument("--json", action="store_true", help="输出 JSON")


def _add_models_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    models = subparsers.add_parser("models", help="模型管理")
    models_sub = models.add_subparsers(dest="models_command", required=True)
    pull = models_sub.add_parser("pull", help="拉取模型（text、image、all 或内置/自定义模型名）")
    pull.add_argument("target", nargs="?", default="all", help="text、image、all 或模型名（默认 all）")
    pull.add_argument("--from", dest="from_dir", default=None, help="从本地齐备模型目录复制")
    pull.add_argument("--home", default=None, help=_HOME_HELP)
    lst = models_sub.add_parser("list", help="列出内置与已安装模型")
    lst.add_argument("--home", default=None, help=_HOME_HELP)
    lst.add_argument("--json", action="store_true", help="输出 JSON")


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
    upload.add_argument("--home", default=None, help=_LOCAL_HOME_HELP)


def _add_download_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    download = subparsers.add_parser("download", help="下载资产文件")
    download.add_argument("asset_id", help="资产 ID")
    download.add_argument("-o", "--output", default=None, help="目标文件路径")
    download.add_argument("--variant", choices=["original", "preview", "proxy"], default="original")
    download.add_argument("--force", action="store_true", help="目标文件已存在时覆盖")
    download.add_argument("--json", action="store_true", help="输出 JSON 响应")
    download.add_argument("--server", default=None, help="主服务地址（默认本机配置端口）")
    download.add_argument("--token", default=None, help="访问令牌（局域网远程调用需要）")
    download.add_argument("--home", default=None, help=_LOCAL_HOME_HELP)


def _add_backup_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    backup = subparsers.add_parser("backup", help="备份数据库与素材对象为 zip 归档")
    backup.add_argument(
        "-o", "--output", default=None, help="备份文件路径（默认 data/backups/cubby-backup-<时间>.zip）"
    )
    backup.add_argument("--home", default=None, help=_HOME_HELP)
    backup.add_argument("--json", action="store_true", help="输出 JSON")
    restore = subparsers.add_parser("restore", help="从备份归档恢复到空数据目录")
    restore.add_argument("archive", help="备份 zip 文件路径")
    restore.add_argument("--home", default=None, help="目标数据目录（须尚无数据库与对象）")
    restore.add_argument("--json", action="store_true", help="输出 JSON")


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


def _start_background_server(
    app: Starlette,
    host: str,
    port: int,
    *,
    name: str,
    handle_cls: type[FileServerHandle] | type[MainServerHandle],
    failure: CubbyError,
) -> FileServerHandle | MainServerHandle:
    """在后台线程启动 uvicorn 服务并等待就绪；不采信代理头改写来源地址。"""
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, access_log=False, proxy_headers=False))
    thread = threading.Thread(target=server.run, name=name, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not server.started and thread.is_alive():
        time.sleep(0.02)
    if not server.started:
        server.should_exit = True
        thread.join(timeout=1)
        raise failure
    return handle_cls(server, thread)


def start_file_server(app: Starlette, host: str, port: int) -> FileServerHandle:
    """在后台线程启动文件通道（关闭访问日志，避免签名令牌进入日志）。"""
    handle = _start_background_server(
        app,
        host,
        port,
        name="cubby-file-channel",
        handle_cls=FileServerHandle,
        failure=CubbyError("RUNTIME_UNAVAILABLE", "文件通道启动失败", hint="检查文件端口是否被占用"),
    )
    assert isinstance(handle, FileServerHandle)
    return handle


def start_main_server(app: Starlette, host: str, port: int) -> MainServerHandle:
    """在后台线程启动主服务：Ctrl+C 由主线程等待循环处理，模式切换时可重建监听。"""
    handle = _start_background_server(
        app,
        host,
        port,
        name="cubby-main-server",
        handle_cls=MainServerHandle,
        failure=CubbyError("RUNTIME_UNAVAILABLE", "主服务启动失败", hint="检查主服务端口是否被占用"),
    )
    assert isinstance(handle, MainServerHandle)
    return handle


def _wait_until_interrupted() -> None:
    """阻塞主线程直到 Ctrl+C；服务与切换线程在后台运行。"""
    try:
        while True:
            time.sleep(0.25)
    except KeyboardInterrupt:
        return


def _browser_url(host: str, port: int) -> str:
    target = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    if ":" in target and not target.startswith("["):
        target = f"[{target}]"
    return f"http://{target}:{port}/"


def host_login_url(url: str, host_secret: str) -> str:
    """生成带主人令牌 fragment 的自动登录地址：fragment 不进服务端日志与 Referer。"""
    return f"{url}#host-token={quote(host_secret, safe='')}"


def _lan_addresses() -> list[str]:
    """列出用于局域网访问的主 IPv4 地址（与 Web UI 模式弹窗共用同一实现）。"""
    return lan_addresses()


def _schedule_browser(url: str, delay: float = 0.8) -> threading.Timer:
    timer = threading.Timer(delay, lambda: webbrowser.open(url))
    timer.daemon = True
    timer.start()
    return timer


def _maybe_open_browser(effective: Config, host_secret: str) -> threading.Timer | None:
    """自动打开的浏览器带上主人令牌 fragment，主人机无需手动登录。"""
    if not effective.server.open_browser or not sys.stdout.isatty():
        return None
    url = host_login_url(_browser_url(effective.server.host, effective.server.port), host_secret)
    return _schedule_browser(url)


def _public_url(public_host: str) -> str:
    text = public_host.strip().rstrip("/")
    return f"{text}/" if "://" in text else f"http://{text}/"


def _print_startup(host: str, port: int, file_port: int, public_host: str | None = None) -> None:
    url = _browser_url(host, port)
    if host in {"0.0.0.0", "::"}:
        addresses = _lan_addresses()
        print(f"主服务：本机 {url}（Web UI / REST / MCP）", flush=True)
        for ip in addresses:
            print(f"局域网访问：http://{ip}:{port}/", flush=True)
        if public_host:
            print(f"公开访问：{_public_url(public_host)}", flush=True)
        if not addresses and not public_host:
            print("局域网访问：请使用本机局域网 IP 访问", flush=True)
        print(f"文件通道：本机 http://127.0.0.1:{file_port}（健康检查 /health）", flush=True)
        print(f"MCP 端点：{url}mcp", flush=True)
        return
    display_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    print(f"主服务：{url}（Web UI / REST / MCP）", flush=True)
    print(f"文件通道：http://{display_host}:{file_port}（健康检查 /health）", flush=True)
    print(f"MCP 端点：{url}mcp", flush=True)


def run_serve(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    ensure_home(home)
    config = load_config(home)
    effective = apply_cli_overrides(config, args)
    context = build_context(home, effective)
    controller = ServerModeController(
        home=home,
        host=effective.server.host,
        port=effective.server.port,
        file_port=effective.server.file_port,
        public_host=effective.server.public_host,
    )
    main_app = create_app(context=context, mode_controller=controller)
    file_app = create_file_app(context=context)
    runtime = ServerRuntime(
        main_app=main_app,
        file_app=file_app,
        host=effective.server.host,
        port=effective.server.port,
        file_port=effective.server.file_port,
        start_main=start_main_server,
        start_file=start_file_server,
    )
    controller.attach(runtime.rebind)
    try:
        runtime.start()
        _print_startup(
            effective.server.host,
            effective.server.port,
            effective.server.file_port,
            effective.server.public_host,
        )
        _maybe_open_browser(effective, context.token_service.ensure_host_token().secret)
        _wait_until_interrupted()
    finally:
        runtime.stop()
        context.close()
    return 0


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "serve":
        return run_serve(args)
    if args.command == "desktop":
        from cubby_library.interfaces.desktop import relay_desktop_to_pythonw, run_desktop

        if relay_desktop_to_pythonw(args):
            return 0
        return run_desktop(args)
    if args.command == "home":
        return run_home_set(args) if args.home_command == "set" else run_home_show(args)
    if args.command == "upload":
        return run_upload(args)
    if args.command == "download":
        return run_download(args)
    if args.command == "backup":
        return run_backup(args)
    if args.command == "restore":
        return run_restore(args)
    if args.command == "doctor":
        return run_doctor(args)
    if args.command == "models":
        if args.models_command == "list":
            return run_models_list(args)
        return run_models_pull(args)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """命令行主入口；返回退出码。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _dispatch(args)
    except CubbyError as exc:
        hint = f"（{exc.hint}）" if exc.hint else ""
        label = "启动失败" if args.command == "serve" else "错误"
        print(f"{label}：{exc.message}{hint}", file=sys.stderr)
        return 1
