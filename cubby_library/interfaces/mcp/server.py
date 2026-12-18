"""MCP streamable-http 端点（/mcp，docs/04 §2）：最小 JSON-RPC 2.0 协议实现。"""

from __future__ import annotations

import json
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from cubby_library import __version__
from cubby_library.auth.principal import Principal
from cubby_library.errors import CubbyError
from cubby_library.interfaces.mcp.descriptions import INSTRUCTIONS
from cubby_library.interfaces.mcp.handlers import run_tool
from cubby_library.interfaces.mcp.tool_definitions import find_tool, tool_definitions
from cubby_library.interfaces.rest.deps import current_principal, get_rest_state, json_body_limit
from cubby_library.services import LibraryServices

_SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18")
_DEFAULT_PROTOCOL = "2025-03-26"


class JsonRpcError(Exception):
    """协议层 JSON-RPC 错误（非工具业务错误）。"""

    def __init__(self, code: int, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class _ParseError(Exception):
    pass


def _negotiate_protocol(params: dict[str, Any]) -> str:
    requested = params.get("protocolVersion")
    if isinstance(requested, str) and requested in _SUPPORTED_PROTOCOLS:
        return requested
    return _DEFAULT_PROTOCOL


def _error_payload(message_id: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}


def _tool_result(is_error: bool, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": is_error,
    }


def _call_tool(
    params: dict[str, Any], principal: Principal, services: LibraryServices, host: str | None
) -> dict[str, Any]:
    name = params.get("name")
    if not isinstance(name, str) or not name:
        raise JsonRpcError(-32602, "Invalid params: name is required")
    if find_tool(name) is None:
        raise JsonRpcError(-32602, f"Unknown tool: {name}")
    arguments = params.get("arguments", {})
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise JsonRpcError(-32602, "Invalid params: arguments must be an object")
    is_error, payload = run_tool(name, arguments, principal, services, host)
    return _tool_result(is_error, payload)


def _dispatch(
    method: str,
    params: dict[str, Any],
    principal: Principal,
    services: LibraryServices,
    host: str | None,
) -> dict[str, Any]:
    if method == "initialize":
        return {
            "protocolVersion": _negotiate_protocol(params),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "cubby-library", "version": __version__},
            "instructions": INSTRUCTIONS,
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": tool_definitions()}
    if method == "tools/call":
        return _call_tool(params, principal, services, host)
    raise JsonRpcError(-32601, f"Method not found: {method}")


def _handle_message(
    message: object,
    principal: Principal,
    services: LibraryServices,
    host: str | None,
) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return _error_payload(None, -32600, "Invalid Request")
    message_id = message.get("id")
    is_notification = "id" not in message
    method = message.get("method")
    if not isinstance(method, str):
        return _error_payload(message_id, -32600, "Invalid Request")
    if method.startswith("notifications/"):
        return None
    params = message.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return _error_payload(message_id, -32602, "Invalid params")
    try:
        result = _dispatch(method, params, principal, services, host)
    except JsonRpcError as exc:
        return None if is_notification else _error_payload(message_id, exc.code, exc.message)
    except Exception:
        return None if is_notification else _error_payload(message_id, -32603, "Internal error")
    if is_notification:
        return None
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _reject_json_constant(value: str) -> object:
    raise ValueError(f"非法 JSON 常量：{value}")


async def _read_json_value(request: Request, max_bytes: int) -> object:
    total = 0
    chunks: list[bytes] = []
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise CubbyError(
                "PAYLOAD_TOO_LARGE",
                "JSON 请求体超过大小上限",
                hint="缩小请求体后重试",
                details={"max_bytes": max_bytes},
            )
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw.strip():
        raise _ParseError
    try:
        return json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, ValueError) as exc:
        raise _ParseError from exc


def _respond(request: Request, payload: object) -> Response:
    accept = request.headers.get("accept", "").lower()
    if "text/event-stream" in accept and "application/json" not in accept:
        body = f"event: message\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        return Response(body, media_type="text/event-stream")
    return JSONResponse(payload)


async def mcp_endpoint(request: Request) -> Response:
    """POST /mcp：本机回环免令牌；局域网仅认 Bearer，不接受 Cookie。"""
    principal = current_principal(request, allow_cookie=False)
    state = get_rest_state(request)
    services: LibraryServices = state.context.services
    host = request.headers.get("host")
    try:
        body = await _read_json_value(request, json_body_limit(state))
    except _ParseError:
        return JSONResponse(_error_payload(None, -32700, "Parse error"), status_code=400)
    if isinstance(body, list):
        if not body:
            return JSONResponse(_error_payload(None, -32600, "Invalid Request"), status_code=400)
        responses = [
            result for item in body if (result := _handle_message(item, principal, services, host)) is not None
        ]
        if not responses:
            return Response(status_code=202)
        return _respond(request, responses)
    result = _handle_message(body, principal, services, host)
    if result is None:
        return Response(status_code=202)
    return _respond(request, result)
