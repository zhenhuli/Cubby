"""8766 文件通道：健康检查与限时签名上传/下载（docs/04 §1.1、docs/03 §6.7）。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from cubby_library.auth.file_tokens import JtiRegistry, token_unauthorized, verify_file_token
from cubby_library.auth.keys import file_signing_key
from cubby_library.config import Config
from cubby_library.errors import CubbyError
from cubby_library.interfaces.context import AppContext, build_context
from cubby_library.interfaces.rest.app import health_payload
from cubby_library.interfaces.rest.common import error_response, install_error_handlers
from cubby_library.runtime import resolve_home
from cubby_library.storage.objects import ObjectStore


@dataclass
class FileChannelState:
    """文件通道运行状态；jti 登记表与签名密钥独立于主服务令牌表。"""

    objects: ObjectStore
    file_key: bytes
    jti_registry: JtiRegistry
    clock: Callable[[], float]


def create_file_state(
    context: AppContext,
    *,
    clock: Callable[[], float] | None = None,
    jti_registry: JtiRegistry | None = None,
) -> FileChannelState:
    return FileChannelState(
        objects=ObjectStore(context.objects_root),
        file_key=file_signing_key(context.session_key),
        jti_registry=jti_registry if jti_registry is not None else JtiRegistry(),
        clock=clock if clock is not None else time.time,
    )


def get_file_state(request: Request) -> FileChannelState:
    return cast(FileChannelState, request.app.state.cubby)


async def health(_request: Request) -> JSONResponse:
    return JSONResponse(health_payload())


async def iter_upload_chunks(
    stream: AsyncIterator[bytes],
    exp: int,
    clock: Callable[[], float],
) -> AsyncIterator[bytes]:
    """流式读取上传体，持续检查签名令牌过期与整体超时（到期立即抛 UNAUTHORIZED）。"""
    iterator = stream.__aiter__()
    while True:
        remaining = exp - clock()
        if remaining <= 0:
            raise token_unauthorized()
        try:
            chunk = await asyncio.wait_for(anext(iterator), timeout=remaining)
        except StopAsyncIteration:
            break
        except TimeoutError as exc:
            raise token_unauthorized() from exc
        if clock() >= exp:
            raise token_unauthorized()
        yield chunk


async def upload_object(request: Request) -> JSONResponse:
    state = get_file_state(request)
    token = str(request.path_params.get("token", ""))
    payload = verify_file_token(state.file_key, token, op="upload", now=state.clock())
    if not state.jti_registry.consume(payload.jti, payload.exp, now=state.clock()):
        raise token_unauthorized()
    chunks = iter_upload_chunks(request.stream(), payload.exp, state.clock)
    stored = await state.objects.write_stream_async(payload.object_key, chunks, max_bytes=payload.max_bytes)
    return JSONResponse(
        {
            "ok": True,
            "object_key": stored.object_key,
            "size_bytes": stored.size_bytes,
            "mime": payload.mime,
        }
    )


async def download_object(request: Request) -> JSONResponse | StreamingResponse:
    state = get_file_state(request)
    token = str(request.path_params.get("token", ""))
    payload = verify_file_token(state.file_key, token, op="download", now=state.clock())
    size = state.objects.size_bytes(payload.object_key)
    return StreamingResponse(
        state.objects.iter_chunks(payload.object_key),
        media_type=payload.mime,
        headers={"Content-Length": str(size)},
    )


async def client_disconnect_handler(_request: Request, _exc: Exception) -> JSONResponse:
    error = CubbyError("INVALID_ARGUMENT", "上传连接已中断", hint="重新申请上传地址并完整重传")
    return error_response(error)


def _routes() -> list[Route]:
    return [
        Route("/health", health),
        Route("/upload/{token}", upload_object, methods=["PUT"]),
        Route("/download/{token}", download_object, methods=["GET"]),
    ]


def create_file_app(
    home: Path | None = None,
    *,
    config: Config | None = None,
    context: AppContext | None = None,
    state: FileChannelState | None = None,
    clock: Callable[[], float] | None = None,
    jti_registry: JtiRegistry | None = None,
) -> Starlette:
    """创建文件通道应用（默认 8766）；可复用主服务 AppContext。"""
    if state is None:
        ctx = context if context is not None else build_context(home if home is not None else resolve_home(), config)
        state = create_file_state(ctx, clock=clock, jti_registry=jti_registry)
    app = Starlette(routes=_routes())
    app.state.cubby = state
    install_error_handlers(app)
    app.add_exception_handler(ClientDisconnect, client_disconnect_handler)
    return app
