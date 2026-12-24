"""检索硬过滤参数校验与规范化（文本检索与传图搜图共用）。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from cubby_library.retrieval.gate import effective_neg_terms
from cubby_library.validation import normalize_tags, normalize_text, validate_schema
from cubby_library.validation.common import field_error, raise_invalid


def _check_finite_duration(payload: Mapping[str, Any]) -> None:
    for key in ("duration_min", "duration_max"):
        value = payload.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and not math.isfinite(float(value)):
            raise_invalid([field_error(key, "range", f"{key} 必须是有限数字", "传入有限数字")], guide="search")


def _normalized_list(raw: Any, *, limit: int, drop: str = "") -> list[str]:
    items = list(raw) if raw else []
    cleaned = [normalize_text(str(item)) for item in items]
    return [item for item in dict.fromkeys(cleaned) if item and item != drop][:limit]


def normalize_filters(payload: Mapping[str, Any]) -> dict[str, Any]:
    validate_schema("search_request.json", payload, guide="search")
    _check_finite_duration(payload)
    raw_query = payload.get("query")
    query = normalize_text(str(raw_query)) if isinstance(raw_query, str) else ""
    return {
        "query": query,
        "media_type": payload.get("media_type"),
        "category": payload.get("category"),
        "tags": normalize_tags([str(item) for item in payload.get("tags", [])]),
        "exclude_tags": normalize_tags([str(item) for item in payload.get("exclude_tags", [])]),
        "status": payload.get("status", "active"),
        "owner": normalize_text(str(payload["owner"])) if "owner" in payload else None,
        "batch_id": normalize_text(str(payload["batch_id"])) if "batch_id" in payload else None,
        "duration_min": payload.get("duration_min"),
        "duration_max": payload.get("duration_max"),
        "limit": int(payload.get("limit", 20)),
        "offset": int(payload.get("offset", 0)),
        "sort": payload.get("sort", "relevance"),
        "diversity": payload.get("diversity", "off"),
        "query_variants": _normalized_list(payload.get("query_variants"), limit=4, drop=query),
        "exclude_terms": _normalized_list(payload.get("exclude_terms"), limit=20),
        "exclude_asset_ids": list(dict.fromkeys(str(item) for item in (payload.get("exclude_asset_ids") or []))),
    }


def is_default_filter(filter_args: Mapping[str, Any]) -> bool:
    return (
        filter_args.get("status") == "active"
        and filter_args.get("media_type") is None
        and filter_args.get("category") is None
        and filter_args.get("owner") is None
        and filter_args.get("batch_id") is None
        and not filter_args.get("include_tags")
        and not filter_args.get("exclude_tags")
        and filter_args.get("duration_min") is None
        and filter_args.get("duration_max") is None
    )


def combine_neg_terms(
    plan_neg_terms: Sequence[str], include_tags: Sequence[str], exclude_terms: Sequence[str]
) -> list[str]:
    """隐式否定词让位于显式 include_tags（D-098）；显式 exclude_terms 不被豁免（D-102）。"""
    implicit = effective_neg_terms(plan_neg_terms, include_tags)
    return list(dict.fromkeys([*implicit, *(item for item in exclude_terms if item)]))


def filter_args(filters: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "status": str(filters["status"]),
        "media_type": filters["media_type"],
        "category": filters["category"],
        "owner": filters["owner"],
        "batch_id": filters["batch_id"],
        "include_tags": list(filters["tags"]),
        "exclude_tags": list(filters["exclude_tags"]),
        "duration_min": filters["duration_min"],
        "duration_max": filters["duration_max"],
    }
