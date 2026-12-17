"""Cubby 命令行入口（阶段 0 仅提供最小 `serve`）。"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

import uvicorn

from cubby_library.interfaces.rest.app import create_app
from cubby_library.runtime import ensure_home, resolve_home


def build_parser() -> argparse.ArgumentParser:
    """构建顶层命令解析器。"""
    parser = argparse.ArgumentParser(prog="cubby", description="Cubby 素材小屋")
    subparsers = parser.add_subparsers(dest="command", required=True)
    serve = subparsers.add_parser("serve", help="启动 Cubby 服务")
    serve.add_argument("--home", default=None, help="运行根目录（默认 CUBBY_HOME 或程序同级目录）")
    serve.add_argument("--host", default="127.0.0.1", help="监听地址")
    serve.add_argument("--port", type=int, default=8765, help="监听端口")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """命令行主入口；返回退出码。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    home = resolve_home(args.home)
    ensure_home(home)
    uvicorn.run(create_app(), host=args.host, port=args.port)
    return 0
