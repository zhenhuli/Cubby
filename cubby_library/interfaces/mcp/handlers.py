"""MCP 工具分发：参数校验复用契约 Schema 并调用服务层（docs/04 §2）。"""

from __future__ import annotations

import logging
from typing import Any

from cubby_library.auth.principal import Principal
from cubby_library.errors import CubbyError
from cubby_library.interfaces.mcp.tool_definitions import find_tool
from cubby_library.services import LibraryServices
from cubby_library.validation import validate_payload_against_schema

_LOG = logging.getLogger(__name__)


def _dispatch_query(
    name: str,
    args: dict[str, Any],
    principal: Principal,
    services: LibraryServices,
    request_host: str | None,
) -> dict[str, Any] | None:
    if name == "get_contract":
        return services.contracts.get_contract(args)
    if name == "library_health":
        return services.governance.health()
    if name == "find_duplicate":
        return services.assets.find_duplicate(file_hash=args.get("file_hash"), asset_key=args.get("asset_key"))
    if name == "get_upload_url":
        return services.transfers.get_upload_url(principal, args, request_host=request_host)
    if name == "get_download_url":
        return services.transfers.get_download_url(principal, args, request_host=request_host)
    if name == "search_assets":
        return services.search.search(principal, args)
    if name == "search_by_image":
        payload = {key: value for key, value in args.items() if key != "image_key"}
        return services.image_search.search_by_image_key(principal, str(args["image_key"]), payload)
    return None


def _dispatch_asset(
    name: str,
    args: dict[str, Any],
    principal: Principal,
    services: LibraryServices,
) -> dict[str, Any]:
    if name == "create_asset":
        return services.assets.create_asset(principal, args)
    if name == "get_asset":
        return services.assets.get_asset(str(args["asset_id"]))
    if name == "update_asset":
        patch = {key: value for key, value in args.items() if key != "asset_id"}
        return services.assets.update_asset(principal, str(args["asset_id"]), patch)
    if name == "archive_asset":
        return services.assets.archive_asset(principal, str(args["asset_id"]))
    if name == "restore_asset":
        return services.assets.restore_asset(principal, str(args["asset_id"]))
    if name == "delete_asset":
        return services.assets.purge_asset(principal, str(args["asset_id"]), args.get("confirm_asset_id"))
    raise CubbyError("INVALID_ARGUMENT", "未知工具", details={"field": "name"})


def _dispatch(
    name: str,
    args: dict[str, Any],
    principal: Principal,
    services: LibraryServices,
    request_host: str | None,
) -> dict[str, Any]:
    result = _dispatch_query(name, args, principal, services, request_host)
    if result is not None:
        return result
    if name == "update_vocabulary":
        return services.governance.update_vocabulary(principal, args)
    return _dispatch_asset(name, args, principal, services)


def run_tool(
    name: str,
    arguments: object,
    principal: Principal,
    services: LibraryServices,
    request_host: str | None,
) -> tuple[bool, dict[str, Any]]:
    """执行工具并返回 (is_error, payload)；业务与参数错误均转为统一错误对象。"""
    tool = find_tool(name)
    if tool is None:
        raise KeyError(name)
    if not isinstance(arguments, dict):
        error = CubbyError("INVALID_ARGUMENT", "工具参数必须是 JSON 对象", hint="用 arguments 对象传参")
        return True, error.to_dict()
    try:
        if name == "update_vocabulary":
            guide = "vocabulary"
        elif name in {"search_assets", "search_by_image"}:
            guide = "search"
        else:
            guide = "ingest"
        validate_payload_against_schema(tool["inputSchema"], arguments, guide=guide)
        payload = _dispatch(name, arguments, principal, services, request_host)
        return False, payload
    except CubbyError as exc:
        return True, exc.to_dict()
    except Exception:
        _LOG.exception("MCP 工具 %s 执行异常", name)
        error = CubbyError("INTERNAL_ERROR", "服务器内部错误", hint="请稍后重试；详细原因已记录到服务端日志")
        return True, error.to_dict()
