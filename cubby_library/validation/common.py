"""字段错误构造与统一 INVALID_ARGUMENT 抛出。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, NoReturn

from cubby_library.errors import CubbyError


def field_error(field: str, code: str, message: str, hint: str = "") -> dict[str, str]:
    """构造 details.errors[] 的单条字段错误。"""
    return {"field": field, "code": code, "message": message, "hint": hint}


def raise_invalid(errors: Sequence[dict[str, str]], *, guide: str = "ingest") -> NoReturn:
    """按统一契约抛出字段校验错误。"""
    details: dict[str, Any] = {"errors": list(errors)}
    if guide:
        details["guide"] = guide
        details["contract_hint"] = f'调用 get_contract(section="guides", names=["{guide}"]) 获取 {guide} 指南与示例'
    raise CubbyError(
        "INVALID_ARGUMENT",
        "字段校验失败",
        hint="按 details.errors 修正字段后重试；调用 get_contract 可获取字段说明与指南",
        details=details,
    )
