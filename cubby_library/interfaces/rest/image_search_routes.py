"""REST 传图搜图端点：请求体为查询图片字节，查询参数为检索硬过滤与分页（D-095）。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse

from cubby_library.errors import CubbyError
from cubby_library.interfaces.rest.asset_routes import search_payload_from_query, services_for
from cubby_library.interfaces.rest.common import read_binary_body
from cubby_library.interfaces.rest.deps import current_principal
from cubby_library.services.image_search import IMAGE_QUERY_MAX_BYTES, IMAGE_QUERY_MIMES, validate_image_match_params
from cubby_library.validation.common import field_error, raise_invalid


def _query_payload(request: Request) -> dict[str, object]:
    params = request.query_params
    if "q" in params:
        raise_invalid(
            [field_error("query", "unknown_key", "传图搜图不支持 q/query 参数", "直接上传图片或传入 image_key")],
            guide="search",
        )
    payload = search_payload_from_query(request)
    sort = payload.get("sort")
    if sort not in (None, "", "relevance"):
        raise_invalid(
            [field_error("sort", "enum", "传图搜图固定按画面相似度排序", "移除 sort 参数或使用 relevance")],
            guide="search",
        )
    payload.pop("sort", None)
    diversity = payload.get("diversity")
    if diversity not in (None, "", "off"):
        raise_invalid(
            [
                field_error(
                    "diversity",
                    "enum",
                    "传图搜图固定按画面相似度排序，不支持多样性重排",
                    "移除 diversity 参数或使用 off",
                )
            ],
            guide="search",
        )
    payload.pop("diversity", None)
    validate_image_match_params(payload)
    return payload


async def search_by_image_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    mime = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if mime not in IMAGE_QUERY_MIMES:
        raise CubbyError(
            "UNSUPPORTED_MEDIA",
            "传图搜图仅支持 JPEG/PNG/WebP 图片",
            hint="设置 Content-Type 为 image/jpeg、image/png 或 image/webp",
        )
    payload = _query_payload(request)
    data = await read_binary_body(request, IMAGE_QUERY_MAX_BYTES, label="查询图片")
    result = services_for(request).image_search.search_by_image_bytes(principal, data, mime, payload)
    return JSONResponse(result)
