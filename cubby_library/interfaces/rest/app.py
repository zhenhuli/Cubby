"""最小 Starlette 应用骨架：阶段 0 提供 `/health` 与静态首页。"""

from __future__ import annotations

from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from cubby_library import APP_NAME, __version__

_INDEX_HTML = Path(__file__).resolve().parents[2] / "static" / "index.html"


def health_payload() -> dict[str, str]:
    """健康检查返回体，字段契约见 contracts/schema/health.schema.json。"""
    return {"status": "ok", "service": APP_NAME, "version": __version__}


async def health(_request: Request) -> JSONResponse:
    return JSONResponse(health_payload())


async def index(_request: Request) -> HTMLResponse:
    return HTMLResponse(_INDEX_HTML.read_text(encoding="utf-8"))


def create_app() -> Starlette:
    """创建主服务应用（8765 端口）。"""
    return Starlette(routes=[Route("/health", health), Route("/", index)])
