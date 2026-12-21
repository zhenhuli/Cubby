"""令牌管理端点：仅主机主人（持有内置主人令牌）可用（docs/04 §4、docs/03 §6.2）。"""

from __future__ import annotations

import json
from urllib.parse import urlparse

from starlette.requests import Request
from starlette.responses import JSONResponse

from cubby_library.auth.principal import require_host
from cubby_library.errors import CubbyError
from cubby_library.interfaces.rest.common import read_json_object
from cubby_library.interfaces.rest.deps import RestState, current_principal, get_rest_state, json_body_limit
from cubby_library.interfaces.rest.server_routes import mode_snapshot
from cubby_library.interfaces.server_runtime import MODE_LAN
from cubby_library.storage.tokens import TokenRecord

SECRET_MASK = "cb_••••••••"
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def token_to_dict(record: TokenRecord, *, include_secret: bool = False) -> dict[str, object]:
    """令牌管理响应字段；列表与更新不返回明文，仅创建与重置一次性返回 secret。"""
    data: dict[str, object] = {
        "token_id": record.token_id,
        "name": record.name,
        "secret_masked": SECRET_MASK,
        "permission": record.permission,
        "enabled": record.enabled,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "last_used_at": record.last_used_at,
        "is_host": record.is_host,
    }
    if include_secret:
        data["secret"] = record.secret
    return data


def _mcp_config_payload(record: TokenRecord, base_url: str) -> dict[str, object]:
    """生成可直接粘贴到 MCP 客户端的 mcpServers JSON 片段。"""
    origin = base_url.rstrip("/")
    url = f"{origin}/mcp"
    config = {
        "mcpServers": {
            "cubby": {
                "type": "http",
                "url": url,
                "headers": {"Authorization": f"Bearer {record.secret}"},
            }
        }
    }
    return {
        "token_id": record.token_id,
        "name": record.name,
        "url": url,
        "is_local": (urlparse(origin).hostname or "").lower() in _LOCAL_HOSTS,
        "config": config,
        "text": json.dumps(config, ensure_ascii=False, indent=2),
    }


def _mcp_base_url(state: RestState, request: Request, record: TokenRecord) -> str:
    """按令牌用途与运行模式选择 MCP 地址：内置令牌走本机，普通令牌必须走局域网地址。"""
    snapshot = mode_snapshot(state)
    if record.is_host:
        local_url = snapshot.get("local_url")
        if isinstance(local_url, str) and local_url.strip():
            return local_url.strip().rstrip("/")
        return "http://127.0.0.1"
    if snapshot.get("mode") != MODE_LAN:
        raise CubbyError(
            "CONFLICT",
            "当前为本机模式，普通令牌的 MCP 配置仅在局域网模式下可用",
            hint="请先切换到局域网模式后再复制",
        )
    public_url = snapshot.get("public_url")
    if isinstance(public_url, str) and public_url.strip():
        return public_url.strip().rstrip("/")
    lan_urls = snapshot.get("lan_urls")
    if isinstance(lan_urls, list) and lan_urls:
        first_url = str(lan_urls[0]).strip()
        if first_url:
            return first_url.rstrip("/")
    request_host = (urlparse(str(request.base_url)).hostname or "").lower()
    if request_host and request_host not in _LOCAL_HOSTS and request_host not in {"0.0.0.0", "::"}:
        return str(request.base_url).rstrip("/")
    raise CubbyError(
        "RUNTIME_UNAVAILABLE",
        "未检测到局域网地址，无法生成可分享的 MCP 配置",
        hint="请确认这台电脑已连接到局域网，或配置 server.public_host",
    )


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
    return JSONResponse(token_to_dict(record, include_secret=True), status_code=201)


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
    return JSONResponse(token_to_dict(record, include_secret=True))


async def token_mcp_config_endpoint(request: Request) -> JSONResponse:
    """按需返回复制用的 MCP 配置；前端只写剪贴板，不渲染令牌明文。"""
    _require_host(request)
    token_id = _token_id(request)
    state = get_rest_state(request)
    record = state.context.token_service.get_token(token_id)
    if record is None:
        raise CubbyError("NOT_FOUND", "令牌不存在", details={"token_id": token_id})
    response = JSONResponse(_mcp_config_payload(record, _mcp_base_url(state, request, record)))
    response.headers["Cache-Control"] = "no-store"
    return response
