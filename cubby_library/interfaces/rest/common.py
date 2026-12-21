"""REST 与文件通道共用的统一错误响应和 JSON 请求体读取。"""

from __future__ import annotations

import json
import logging

from starlette.applications import Starlette
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from cubby_library.errors import CubbyError
from cubby_library.validation.common import field_error, raise_invalid

_LOG = logging.getLogger(__name__)


def parse_strict_int(raw: str, key: str) -> int:
    """解析查询参数整数：拒绝下划线数字字面量等宽松写法（与 D-054 数值参数口径一致）。"""
    if "_" in raw:
        raise_invalid([field_error(key, "type", f"{key} 必须是整数", "传入合法整数")], guide="")
    try:
        return int(raw)
    except ValueError:
        raise_invalid([field_error(key, "type", f"{key} 必须是整数", "传入合法整数")], guide="")


def error_response(exc: CubbyError) -> JSONResponse:
    """把业务错误转为统一错误对象；RATE_LIMITED 附带 Retry-After 响应头。"""
    headers: dict[str, str] = {}
    if exc.code == "RATE_LIMITED":
        retry_after = exc.details.get("retry_after")
        if isinstance(retry_after, int) and retry_after > 0:
            headers["Retry-After"] = str(retry_after)
    return JSONResponse(exc.to_dict(), status_code=exc.status, headers=headers)


def internal_error_response() -> JSONResponse:
    """未预期错误：不返回堆栈、异常详情或真实磁盘路径。"""
    error = CubbyError(
        "INTERNAL_ERROR",
        "服务器内部错误",
        hint="请稍后重试；详细原因已记录到服务端日志",
    )
    return error_response(error)


async def cubby_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, CubbyError):
        return error_response(exc)
    return internal_error_response()


async def http_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        return internal_error_response()
    if exc.status_code == 404:
        error = CubbyError("NOT_FOUND", "接口或资源不存在", status=404)
    elif exc.status_code == 405:
        error = CubbyError("INVALID_ARGUMENT", "请求方法不允许", status=405)
    else:
        error = CubbyError("INVALID_ARGUMENT", "请求无法处理", status=exc.status_code)
    return error_response(error)


async def internal_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    _LOG.error("REST 未预期异常", exc_info=exc)
    return internal_error_response()


def install_error_handlers(app: Starlette) -> None:
    """安装统一错误处理器，保证 REST 与文件通道错误对象同构。"""
    app.add_exception_handler(CubbyError, cubby_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, internal_error_handler)


def client_ip(request: Request) -> str:
    """来源 IP（仅用于登录限流；uvicorn 已关闭 proxy_headers，不信任代理头；不参与授权判定）。"""
    client = request.client
    if client is None or not client.host:
        return "unknown"
    return client.host


def _reject_json_constant(value: str) -> object:
    raise ValueError(f"非法 JSON 常量：{value}")


async def read_binary_body(request: Request, max_bytes: int, *, label: str) -> bytes:
    """限制大小读取二进制请求体；空请求体交由调用方按字段校验或媒体类型处理。"""
    total = 0
    chunks: list[bytes] = []
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise CubbyError(
                "PAYLOAD_TOO_LARGE",
                f"{label}超过大小上限",
                hint=f"压缩或缩小{label}后重试",
                details={"max_bytes": max_bytes},
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def read_json_object(request: Request, max_bytes: int) -> dict[str, object]:
    """限制大小并解析 JSON 对象请求体；失败统一抛 CubbyError。"""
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
        raise_invalid([field_error("$", "required", "请求体不能为空", "提供 JSON 对象")], guide="")
    try:
        data = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, ValueError):
        raise_invalid([field_error("$", "invalid", "请求体不是合法 JSON", "提供 JSON 对象")], guide="")
    if not isinstance(data, dict):
        raise_invalid([field_error("$", "type", "请求体必须是 JSON 对象", "提供 JSON 对象")], guide="")
    return {str(key): value for key, value in data.items()}
