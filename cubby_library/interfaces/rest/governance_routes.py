"""REST 治理端点：健康度、标签、词表、审计、用量与向量重算（docs/04 §4）。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse

from cubby_library.interfaces.rest.asset_routes import services_for
from cubby_library.interfaces.rest.common import read_json_object
from cubby_library.interfaces.rest.deps import current_principal, get_rest_state, json_body_limit
from cubby_library.validation.common import field_error, raise_invalid


def _optional_int(request: Request, key: str, default: int | None) -> int | None:
    raw = request.query_params.get(key)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise_invalid([field_error(key, "type", f"{key} 必须是整数", "传入合法整数")], guide="")


async def api_health_endpoint(request: Request) -> JSONResponse:
    current_principal(request)
    return JSONResponse(services_for(request).governance.health())


async def tags_endpoint(request: Request) -> JSONResponse:
    current_principal(request)
    return JSONResponse(services_for(request).governance.tags())


async def vocabulary_get_endpoint(request: Request) -> JSONResponse:
    current_principal(request)
    return JSONResponse(services_for(request).governance.vocabulary())


async def vocabulary_put_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    state = get_rest_state(request)
    payload = await read_json_object(request, json_body_limit(state))
    data = services_for(request).governance.update_vocabulary(principal, payload)
    return JSONResponse(data)


async def audit_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    limit = _optional_int(request, "limit", 50)
    offset = _optional_int(request, "offset", 0)
    result = services_for(request).governance.audit(
        principal,
        limit=50 if limit is None else limit,
        offset=0 if offset is None else offset,
        action=request.query_params.get("action") or None,
        asset_id=request.query_params.get("asset_id") or None,
        actor=request.query_params.get("actor") or None,
        since=request.query_params.get("since") or None,
        until=request.query_params.get("until") or None,
    )
    return JSONResponse(result)


async def usage_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    days = _optional_int(request, "days", None)
    return JSONResponse(services_for(request).governance.usage(principal, days))


async def vector_reindex_endpoint(request: Request) -> JSONResponse:
    principal = current_principal(request)
    result = services_for(request).governance.reindex(principal)
    return JSONResponse(result)
