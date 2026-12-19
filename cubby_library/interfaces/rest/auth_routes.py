"""公开端点与登录会话：/api/config、/api/login、/api/logout（docs/04 §4）。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse

from cubby_library import APP_NAME, __version__
from cubby_library.auth.keys import cookie_signing_key
from cubby_library.auth.session import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    issue_session_cookie,
)
from cubby_library.errors import CubbyError
from cubby_library.interfaces.rest.common import client_ip, read_json_object
from cubby_library.interfaces.rest.deps import current_principal, get_rest_state, json_body_limit
from cubby_library.interfaces.server_runtime import mode_for_host
from cubby_library.validation.common import field_error, raise_invalid

APP_TITLE = "Cubby"


def config_payload(*, is_host: bool, mode: str = "local") -> dict[str, object]:
    """公开配置只返回基础信息，不泄漏真实路径、密钥或令牌；is_host 按所带凭证判定。"""
    return {"name": APP_NAME, "title": APP_TITLE, "version": __version__, "is_host": is_host, "mode": mode}


def _request_mode(request: Request) -> str:
    state = get_rest_state(request)
    if state.mode_controller is not None:
        return state.mode_controller.current_mode()
    return mode_for_host(state.context.config.server.host)


async def config_info(request: Request) -> JSONResponse:
    is_host = False
    try:
        is_host = current_principal(request).is_host
    except CubbyError:
        is_host = False
    return JSONResponse(config_payload(is_host=is_host, mode=_request_mode(request)))


def _unauthorized_login() -> CubbyError:
    return CubbyError("UNAUTHORIZED", "令牌无效或已停用", hint="检查令牌是否正确或联系管理员")


async def login(request: Request) -> JSONResponse:
    state = get_rest_state(request)
    ip = client_ip(request)
    now = state.now()
    state.rate_limiter.begin_attempt(ip, now)
    try:
        payload = await read_json_object(request, json_body_limit(state))
        raw_token = payload.get("token")
        if not isinstance(raw_token, str) or not raw_token.strip():
            raise_invalid([field_error("token", "required", "缺少令牌", "提供访问令牌字符串")], guide="")
        record = state.context.token_service.authenticate_secret(raw_token.strip())
    except BaseException:
        state.rate_limiter.release_attempt(ip, now)
        raise
    if record is None:
        raise _unauthorized_login()
    state.rate_limiter.record_success(ip)
    cookie_key = cookie_signing_key(state.context.session_key)
    cookie_value = issue_session_cookie(cookie_key, record.token_id, secret=record.secret, now=now)
    response = JSONResponse(
        {"ok": True, "name": record.name, "permission": record.permission, "is_host": record.is_host}
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=cookie_value,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="strict",
        path="/",
    )
    return response


async def logout(_request: Request) -> JSONResponse:
    response = JSONResponse({"ok": True})
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/", httponly=True, samesite="strict")
    return response


async def session_info(request: Request) -> JSONResponse:
    """当前登录身份（Web UI 状态栏与权限联动）；未认证返回 UNAUTHORIZED。"""
    principal = current_principal(request)
    return JSONResponse(
        {
            "is_host": principal.is_host,
            "name": principal.name,
            "actor": principal.actor,
            "permission": principal.permission,
        }
    )
