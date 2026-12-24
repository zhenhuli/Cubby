"""REST 资产端点：列表/搜索、详情、编辑、归档、恢复与彻底删除（docs/04 §4）。"""

from __future__ import annotations

import math

from starlette.datastructures import QueryParams
from starlette.requests import Request
from starlette.responses import JSONResponse

from cubby_library.interfaces.rest.common import read_json_object
from cubby_library.interfaces.rest.deps import current_principal, get_rest_state, json_body_limit
from cubby_library.services import LibraryServices
from cubby_library.validation.common import field_error, raise_invalid

_STRING_PARAMS = ("media_type", "category", "status", "owner", "batch_id", "sort", "diversity")
_LIST_PARAMS = ("tags", "exclude_tags", "query_variants", "exclude_terms", "exclude_asset_ids")
_FLOAT_PARAMS = ("duration_min", "duration_max")
_INT_PARAMS = ("limit", "offset")
_KNOWN_PARAMS = frozenset({"q", *_STRING_PARAMS, *_LIST_PARAMS, *_FLOAT_PARAMS, *_INT_PARAMS})


def services_for(request: Request) -> LibraryServices:
    return get_rest_state(request).context.services


def _parse_number(params: QueryParams, key: str, converter: type[float] | type[int]) -> object:
    raw = params.get(key)
    text = str(raw)
    if "_" in text:
        raise_invalid([field_error(key, "type", f"{key} 必须是数字", "传入合法数字")], guide="")
    try:
        value = converter(text)
    except (TypeError, ValueError):
        raise_invalid([field_error(key, "type", f"{key} 必须是数字", "传入合法数字")], guide="")
    if converter is float and not math.isfinite(value):
        raise_invalid([field_error(key, "range", f"{key} 必须是有限数字", "传入有限数字")], guide="")
    return value


def _parse_list_param(request: Request, key: str) -> list[str]:
    values: list[str] = []
    for raw in request.query_params.getlist(key):
        values.extend(part.strip() for part in raw.split(",") if part.strip())
    return values


def search_payload_from_query(request: Request) -> dict[str, object]:
    """把 GET 查询参数映射为 search_request.json 入参（未知参数交由 Schema 拒绝）。"""
    params = request.query_params
    payload: dict[str, object] = {}
    if "q" in params:
        payload["query"] = params.get("q", "")
    for key in _STRING_PARAMS:
        if key in params:
            payload[key] = params.get(key, "")
    for key in _LIST_PARAMS:
        if key in params:
            payload[key] = _parse_list_param(request, key)
    for key in _FLOAT_PARAMS:
        if key in params:
            payload[key] = _parse_number(params, key, float)
    for key in _INT_PARAMS:
        if key in params:
            payload[key] = _parse_number(params, key, int)
    for key in set(params.keys()):
        if key not in _KNOWN_PARAMS:
            payload[key] = params.get(key, "")
    return payload


def _asset_id(request: Request) -> str:
    return str(request.path_params.get("asset_id", ""))


async def list_assets_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    payload = search_payload_from_query(request)
    result = services_for(request).search.search(principal, payload)
    return JSONResponse(result)


async def get_asset_endpoint(request: Request) -> JSONResponse:
    current_principal(request)
    asset = services_for(request).assets.get_asset(_asset_id(request))
    return JSONResponse(asset)


async def near_duplicates_endpoint(request: Request) -> JSONResponse:
    current_principal(request)
    result = services_for(request).assets.find_near_duplicates(_asset_id(request))
    return JSONResponse(result)


async def patch_asset_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    state = get_rest_state(request)
    payload = await read_json_object(request, json_body_limit(state))
    updated = services_for(request).assets.update_asset(principal, _asset_id(request), payload)
    return JSONResponse(updated)


async def archive_asset_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    asset = services_for(request).assets.archive_asset(principal, _asset_id(request))
    return JSONResponse(asset)


async def restore_asset_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    asset = services_for(request).assets.restore_asset(principal, _asset_id(request))
    return JSONResponse(asset)


async def purge_asset_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    state = get_rest_state(request)
    payload = await read_json_object(request, json_body_limit(state))
    result = services_for(request).assets.purge_asset(principal, _asset_id(request), payload.get("confirm_asset_id"))
    return JSONResponse(result)
