"""令牌管理端点：仅主机主人（持有内置主人令牌）可用（docs/04 §4、docs/03 §6.2）。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse

from cubby_library.auth.principal import require_host
from cubby_library.interfaces.rest.common import read_json_object
from cubby_library.interfaces.rest.deps import current_principal, get_rest_state, json_body_limit
from cubby_library.storage.tokens import TokenRecord


def token_to_dict(record: TokenRecord) -> dict[str, object]:
    """令牌管理响应字段；仅本机管理端点返回明文 secret。"""
    return {
        "token_id": record.token_id,
        "name": record.name,
        "secret": record.secret,
        "permission": record.permission,
        "enabled": record.enabled,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "last_used_at": record.last_used_at,
        "is_host": record.is_host,
    }


def _require_host(request: Request) -> None:
    require_host(current_principal(request))


def _token_id(request: Request) -> str:
    return str(request.path_params.get("token_id", ""))


async def list_tokens_endpoint(request: Request) -> JSONResponse:
    _require_host(request)
    items = [token_to_dict(record) for record in get_rest_state(request).context.token_service.list_tokens()]
    return JSONResponse({"items": items, "total": len(items)})


async def create_token_endpoint(request: Request) -> JSONResponse:
    _require_host(request)
    state = get_rest_state(request)
    payload = await read_json_object(request, json_body_limit(state))
    record = state.context.token_service.create(payload)
    return JSONResponse(token_to_dict(record), status_code=201)


async def update_token_endpoint(request: Request) -> JSONResponse:
    _require_host(request)
    state = get_rest_state(request)
    payload = await read_json_object(request, json_body_limit(state))
    record = state.context.token_service.update(_token_id(request), payload)
    return JSONResponse(token_to_dict(record))


async def delete_token_endpoint(request: Request) -> JSONResponse:
    _require_host(request)
    get_rest_state(request).context.token_service.delete(_token_id(request))
    return JSONResponse({"ok": True})


async def reset_token_endpoint(request: Request) -> JSONResponse:
    _require_host(request)
    record = get_rest_state(request).context.token_service.reset(_token_id(request))
    return JSONResponse(token_to_dict(record))
