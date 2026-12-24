"""REST 媒体端点：流式返回并支持单段 Range（docs/04 §4、docs/03 §6.9）。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from cubby_library.errors import CubbyError
from cubby_library.interfaces.rest.asset_routes import services_for
from cubby_library.interfaces.rest.deps import current_principal, get_rest_state
from cubby_library.storage.objects import ObjectStore
from cubby_library.validation.common import field_error, raise_invalid

_CHUNK_SIZE = 64 * 1024


class RangeNotSatisfiable(Exception):
    """Range 越界、多段或格式非法，统一转 416。"""


def parse_range_header(header: str, size: int) -> tuple[int, int]:
    """解析单段 bytes Range，返回闭区间 (start, end)；非法抛 RangeNotSatisfiable。"""
    spec = header.strip()
    if not spec.lower().startswith("bytes=") or size <= 0:
        raise RangeNotSatisfiable
    raw = spec[6:].strip()
    if not raw or "," in raw or "-" not in raw:
        raise RangeNotSatisfiable
    start_text, _, end_text = raw.partition("-")
    try:
        if not start_text:
            suffix = int(end_text)
            if suffix <= 0:
                raise RangeNotSatisfiable
            start = max(0, size - suffix)
            end = size - 1
        else:
            start = int(start_text)
            end = int(end_text) if end_text else size - 1
    except ValueError as exc:
        raise RangeNotSatisfiable from exc
    if start < 0 or start >= size or start > end:
        raise RangeNotSatisfiable
    return start, min(end, size - 1)


def _open_range(path: Path, start: int) -> BinaryIO:
    try:
        handle = path.open("rb")
        handle.seek(start)
        return handle
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "读取媒体对象失败", hint="检查 data/objects 目录") from exc


def _read_chunks(handle: BinaryIO, length: int) -> Iterator[bytes]:
    remaining = length
    try:
        while remaining > 0:
            chunk = handle.read(min(_CHUNK_SIZE, remaining))
            if not chunk:
                return
            remaining -= len(chunk)
            yield chunk
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "读取媒体对象失败", hint="检查 data/objects 目录") from exc


def iter_file_range(path: Path, start: int, length: int) -> Iterator[bytes]:
    """从对象文件流式读取指定区间；读取失败统一 STORAGE_ERROR。"""
    with _open_range(path, start) as handle:
        yield from _read_chunks(handle, length)


def _range_error(size: int) -> JSONResponse:
    error = CubbyError(
        "INVALID_ARGUMENT",
        "Range 请求不合法",
        hint="仅支持单个 bytes=start-end 区间且不得越界",
        details={"size_bytes": size},
        status=416,
    )
    return JSONResponse(error.to_dict(), status_code=416, headers={"Content-Range": f"bytes */{size}"})


async def media_endpoint(request: Request) -> Response:
    principal = current_principal(request)
    asset_id = str(request.path_params.get("asset_id", ""))
    variant = request.query_params.get("variant", "original")
    if variant not in {"original", "preview", "proxy"}:
        raise_invalid([field_error("variant", "enum", "variant 只能是 original/preview/proxy", "选择变体")], guide="")
    services = services_for(request)
    resolved = services.assets.resolve_media(asset_id, variant)
    objects = ObjectStore(get_rest_state(request).context.objects_root)
    if not objects.exists(resolved.object_key):
        raise CubbyError("NOT_FOUND", "对象不存在", details={"object_key": resolved.object_key})
    size = objects.size_bytes(resolved.object_key)
    path = objects.path_for(resolved.object_key)
    range_header = request.headers.get("range")
    if range_header:
        try:
            start, end = parse_range_header(range_header, size)
        except RangeNotSatisfiable:
            return _range_error(size)
        length = end - start + 1
        headers = {
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
        }
        return StreamingResponse(
            iter_file_range(path, start, length),
            status_code=206,
            media_type=resolved.mime,
            headers=headers,
        )
    if request.query_params.get("download") == "1":
        services.assets.record_download(principal, asset_id, variant)
    headers = {"Accept-Ranges": "bytes", "Content-Length": str(size)}
    return StreamingResponse(iter_file_range(path, 0, size), media_type=resolved.mime, headers=headers)
