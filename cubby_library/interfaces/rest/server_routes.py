"""主机专属服务控制端点：运行状态、本机/局域网模式切换与优雅停止（docs/04 §4）。"""

from __future__ import annotations

import dataclasses

from starlette.requests import Request
from starlette.responses import JSONResponse

from cubby_library.auth.principal import require_host
from cubby_library.config import host_for_mode, set_server_host
from cubby_library.errors import CubbyError
from cubby_library.interfaces.rest.common import read_json_object
from cubby_library.interfaces.rest.deps import current_principal, get_rest_state, json_body_limit
from cubby_library.interfaces.server_control import server_status_payload
from cubby_library.validation.common import field_error, raise_invalid


def _mode_from_payload(payload: dict[str, object]) -> str:
    mode = payload.get("mode")
    if not isinstance(mode, str) or mode not in {"local", "lan"}:
        raise_invalid([field_error("mode", "enum", "模式只能是 local 或 lan", "使用 local 或 lan")], guide="")
    return mode


async def server_status_endpoint(request: Request) -> JSONResponse:
    require_host(current_principal(request))
    return JSONResponse(server_status_payload(get_rest_state(request).context.config))


async def server_mode_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    require_host(principal)
    state = get_rest_state(request)
    payload = await read_json_object(request, json_body_limit(state))
    mode = _mode_from_payload(payload)
    current = state.context.config
    host = host_for_mode(mode)
    changed = host != current.server.host
    set_server_host(state.context.home, host)
    state.context.services.governance.record_server_mode(principal, mode, host)
    restarting = changed and state.control is not None
    if restarting and state.control is not None:
        state.control.request_mode(mode)
    target = dataclasses.replace(current, server=dataclasses.replace(current.server, host=host))
    result = server_status_payload(target)
    result.update({"ok": True, "changed": changed, "restarting": restarting})
    return JSONResponse(result)


async def server_shutdown_endpoint(request: Request) -> JSONResponse:
    require_host(current_principal(request))
    state = get_rest_state(request)
    if state.control is None:
        raise CubbyError("RUNTIME_UNAVAILABLE", "当前运行方式不支持停止服务", hint="在运行服务的窗口或终端中停止")
    state.control.request_stop()
    return JSONResponse({"ok": True, "stopping": True})
