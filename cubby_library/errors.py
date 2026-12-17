"""统一业务错误类型与错误码状态映射（契约见 docs/03 §5）。"""

from __future__ import annotations

from typing import Any

ERROR_STATUS: dict[str, int] = {
    "INVALID_ARGUMENT": 400,
    "UNAUTHORIZED": 401,
    "FORBIDDEN": 403,
    "NOT_FOUND": 404,
    "CONFLICT": 409,
    "REVISION_CONFLICT": 409,
    "PAYLOAD_TOO_LARGE": 413,
    "UNSUPPORTED_MEDIA": 415,
    "RATE_LIMITED": 429,
    "MODEL_UNAVAILABLE": 503,
    "RUNTIME_UNAVAILABLE": 503,
    "STORAGE_ERROR": 500,
    "CONFIG_ERROR": 500,
    "INTERNAL_ERROR": 500,
}


class CubbyError(Exception):
    """业务错误：接口层统一转为 `{error: {code, message, hint, details}}`。"""

    def __init__(
        self,
        code: str,
        message: str,
        hint: str = "",
        details: dict[str, Any] | None = None,
        status: int | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.hint = hint
        self.details: dict[str, Any] = dict(details) if details is not None else {}
        self.status = status if status is not None else ERROR_STATUS.get(code, 500)
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        """返回统一错误对象，供 REST 与 MCP 共用。"""
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "hint": self.hint,
                "details": self.details,
            }
        }
