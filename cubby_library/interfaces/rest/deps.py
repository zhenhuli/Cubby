"""REST 请求状态与认证依赖（从请求解析当前主体与统一配置）。"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import cast

from starlette.requests import Request

from cubby_library.auth.authenticator import RequestCredentials, resolve_principal
from cubby_library.auth.principal import Principal
from cubby_library.auth.rate_limit import LoginRateLimiter
from cubby_library.auth.session import SESSION_COOKIE_NAME
from cubby_library.interfaces.context import AppContext
from cubby_library.interfaces.server_runtime import ServerModeController


@dataclass
class RestState:
    """挂载在 `app.state.cubby` 的主服务运行状态。"""

    context: AppContext
    clock: Callable[[], float] = time.time
    rate_limiter: LoginRateLimiter = field(default_factory=LoginRateLimiter)
    mode_controller: ServerModeController | None = None

    def now(self) -> float:
        return self.clock()


def get_rest_state(request: Request) -> RestState:
    return cast(RestState, request.app.state.cubby)


def current_principal(request: Request, *, allow_cookie: bool = True) -> Principal:
    """解析当前请求的认证主体；未认证抛 UNAUTHORIZED（来源 IP 不参与授权判定）。"""
    state = get_rest_state(request)
    credentials = RequestCredentials(
        client_host=request.client.host if request.client else None,
        authorization=request.headers.get("authorization"),
        cookie=request.cookies.get(SESSION_COOKIE_NAME),
    )
    return resolve_principal(
        state.context.token_service,
        state.context.session_key,
        credentials,
        now=state.now(),
        allow_cookie=allow_cookie,
    )


def json_body_limit(state: RestState) -> int:
    return state.context.config.storage.max_json_body_kb * 1024
