"""运行模式端点：仅主机可查看详情与切换本机/局域网模式（docs/04 §4）。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse

from cubby_library.auth.principal import require_host
from cubby_library.errors import CubbyError
from cubby_library.interfaces.rest.common import read_json_object
from cubby_library.interfaces.rest.deps import RestState, current_principal, get_rest_state, json_body_limit
from cubby_library.interfaces.server_runtime import MODE_LAN, MODE_LOCAL, ServerModeController, mode_for_host


def _require_host(request: Request) -> None:
    require_host(current_principal(request))


def _mode_snapshot(state: RestState) -> dict[str, object]:
    if state.mode_controller is not None:
        return state.mode_controller.snapshot()
    server = state.context.config.server
    return {
        "mode": mode_for_host(server.host),
        "host": server.host,
        "port": server.port,
        "file_port": server.file_port,
        "local_url": f"http://127.0.0.1:{server.port}/",
        "lan_urls": [],
        "public_url": None,
        "switchable": False,
        "pending_mode": None,
        "last_error": None,
    }


async def server_mode_endpoint(request: Request) -> JSONResponse:
    _require_host(request)
    return JSONResponse(_mode_snapshot(get_rest_state(request)))


async def switch_server_mode_endpoint(request: Request) -> JSONResponse:
    _require_host(request)
    state = get_rest_state(request)
    payload = await read_json_object(request, json_body_limit(state))
    mode = payload.get("mode")
    if not isinstance(mode, str) or mode not in {MODE_LOCAL, MODE_LAN}:
        raise CubbyError("INVALID_ARGUMENT", "运行模式无效", hint="mode 只能是 local 或 lan")
    controller: ServerModeController | None = state.mode_controller
    if controller is None:
        raise CubbyError("RUNTIME_UNAVAILABLE", "当前运行方式不支持在界面中切换", hint="请重启 Cubby")
    return JSONResponse(controller.request_switch(mode))
