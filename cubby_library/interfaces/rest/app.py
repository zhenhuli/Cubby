"""主服务 Starlette 应用（8765）：健康检查、静态首页、会话与令牌管理。"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from cubby_library import APP_NAME, __version__
from cubby_library.auth.rate_limit import LoginRateLimiter
from cubby_library.config import Config
from cubby_library.interfaces.context import AppContext, build_context
from cubby_library.interfaces.mcp import mcp_endpoint
from cubby_library.interfaces.rest.asset_routes import (
    archive_asset_endpoint,
    get_asset_endpoint,
    list_assets_endpoint,
    near_duplicates_endpoint,
    patch_asset_endpoint,
    purge_asset_endpoint,
    restore_asset_endpoint,
)
from cubby_library.interfaces.rest.auth_routes import config_info, login, logout, session_info
from cubby_library.interfaces.rest.common import install_error_handlers
from cubby_library.interfaces.rest.deps import RestState
from cubby_library.interfaces.rest.governance_routes import (
    api_health_endpoint,
    audit_endpoint,
    tags_endpoint,
    usage_endpoint,
    vector_reindex_endpoint,
    vocabulary_get_endpoint,
    vocabulary_put_endpoint,
)
from cubby_library.interfaces.rest.guard import RequestGuardMiddleware, allowed_hostnames_for
from cubby_library.interfaces.rest.image_search_routes import search_by_image_endpoint
from cubby_library.interfaces.rest.media_routes import media_endpoint
from cubby_library.interfaces.rest.server_routes import server_mode_endpoint, switch_server_mode_endpoint
from cubby_library.interfaces.rest.token_routes import (
    create_token_endpoint,
    delete_token_endpoint,
    list_tokens_endpoint,
    reset_token_endpoint,
    token_mcp_config_endpoint,
    update_token_endpoint,
)
from cubby_library.interfaces.server_runtime import ServerModeController
from cubby_library.runtime import resolve_home

_INDEX_HTML = Path(__file__).resolve().parents[2] / "static" / "index.html"
_LOGO_PNG = Path(__file__).resolve().parents[2] / "static" / "logo.png"
_FAVICON_PNG = Path(__file__).resolve().parents[2] / "static" / "favicon.png"
_FAVICON_ICO = Path(__file__).resolve().parents[2] / "static" / "favicon.ico"
_CSP_NONCE_PLACEHOLDER = "__CSP_NONCE__"
_CSP_TEMPLATE = (
    "default-src 'self'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
    "img-src 'self' blob:; media-src 'self' blob:; connect-src 'self'; font-src 'self'; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


def health_payload() -> dict[str, str]:
    """健康检查返回体，字段契约见 contracts/schema/health.schema.json。"""
    return {"status": "ok", "service": APP_NAME, "version": __version__}


async def health(_request: Request) -> JSONResponse:
    return JSONResponse(health_payload())


async def index(_request: Request) -> HTMLResponse:
    nonce = secrets.token_urlsafe(16)
    html = _INDEX_HTML.read_text(encoding="utf-8").replace(_CSP_NONCE_PLACEHOLDER, nonce)
    response = HTMLResponse(html)
    response.headers["Content-Security-Policy"] = _CSP_TEMPLATE.format(nonce=nonce)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


def _static_icon(path: Path, media_type: str) -> Response:
    response = Response(path.read_bytes(), media_type=media_type)
    response.headers["Cache-Control"] = "public, max-age=86400"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


async def logo_png(_request: Request) -> Response:
    return _static_icon(_LOGO_PNG, "image/png")


async def favicon_png(_request: Request) -> Response:
    return _static_icon(_FAVICON_PNG, "image/png")


async def favicon_ico(_request: Request) -> Response:
    return _static_icon(_FAVICON_ICO, "image/x-icon")


def _routes() -> list[Route]:
    return [
        Route("/health", health),
        Route("/", index),
        Route("/logo.png", logo_png),
        Route("/favicon.png", favicon_png),
        Route("/favicon.ico", favicon_ico),
        Route("/api/config", config_info),
        Route("/api/login", login, methods=["POST"]),
        Route("/api/logout", logout, methods=["POST"]),
        Route("/api/session", session_info, methods=["GET"]),
        Route("/api/server/mode", server_mode_endpoint, methods=["GET"]),
        Route("/api/server/mode", switch_server_mode_endpoint, methods=["POST"]),
        Route("/mcp", mcp_endpoint, methods=["POST"]),
        Route("/api/tokens", list_tokens_endpoint, methods=["GET"]),
        Route("/api/tokens", create_token_endpoint, methods=["POST"]),
        Route("/api/tokens/{token_id}", update_token_endpoint, methods=["PATCH"]),
        Route("/api/tokens/{token_id}", delete_token_endpoint, methods=["DELETE"]),
        Route("/api/tokens/{token_id}/reset", reset_token_endpoint, methods=["POST"]),
        Route("/api/tokens/{token_id}/mcp-config", token_mcp_config_endpoint, methods=["GET"]),
        Route("/api/assets", list_assets_endpoint, methods=["GET"]),
        Route("/api/search/image", search_by_image_endpoint, methods=["POST"]),
        Route("/api/assets/{asset_id}", get_asset_endpoint, methods=["GET"]),
        Route("/api/assets/{asset_id}", patch_asset_endpoint, methods=["PATCH"]),
        Route("/api/assets/{asset_id}/media", media_endpoint, methods=["GET"]),
        Route("/api/assets/{asset_id}/near-duplicates", near_duplicates_endpoint, methods=["GET"]),
        Route("/api/assets/{asset_id}/archive", archive_asset_endpoint, methods=["POST"]),
        Route("/api/assets/{asset_id}/restore", restore_asset_endpoint, methods=["POST"]),
        Route("/api/assets/{asset_id}/purge", purge_asset_endpoint, methods=["POST"]),
        Route("/api/health", api_health_endpoint, methods=["GET"]),
        Route("/api/tags", tags_endpoint, methods=["GET"]),
        Route("/api/vocabulary", vocabulary_get_endpoint, methods=["GET"]),
        Route("/api/vocabulary", vocabulary_put_endpoint, methods=["PUT"]),
        Route("/api/audit", audit_endpoint, methods=["GET"]),
        Route("/api/usage", usage_endpoint, methods=["GET"]),
        Route("/api/vector/reindex", vector_reindex_endpoint, methods=["POST"]),
    ]


def create_app(
    home: Path | None = None,
    *,
    config: Config | None = None,
    context: AppContext | None = None,
    clock: Callable[[], float] | None = None,
    rate_limiter: LoginRateLimiter | None = None,
    mode_controller: ServerModeController | None = None,
) -> Starlette:
    """创建主服务应用；可传入共享 context（CLI 与文件通道复用同一运行根）。"""
    ctx = context if context is not None else build_context(home if home is not None else resolve_home(), config)
    state = RestState(
        context=ctx,
        clock=clock if clock is not None else time.time,
        rate_limiter=rate_limiter if rate_limiter is not None else LoginRateLimiter(),
        mode_controller=mode_controller,
    )
    app = Starlette(routes=_routes())
    app.state.cubby = state
    install_error_handlers(app)
    app.add_middleware(RequestGuardMiddleware, allowed_hostnames=allowed_hostnames_for(ctx.config.server.public_host))
    return app
