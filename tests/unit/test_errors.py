from __future__ import annotations

import pytest

from cubby_library.errors import ERROR_STATUS, CubbyError


def test_error_status_mapping_is_complete() -> None:
    expected = {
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
    assert expected == ERROR_STATUS


def test_error_defaults_and_payload() -> None:
    err = CubbyError("INVALID_ARGUMENT", "字段校验失败", hint="修正后重试")
    assert err.status == 400
    assert err.details == {}
    assert err.to_dict() == {
        "error": {
            "code": "INVALID_ARGUMENT",
            "message": "字段校验失败",
            "hint": "修正后重试",
            "details": {},
        }
    }
    assert str(err) == "字段校验失败"


def test_error_custom_details_and_status() -> None:
    details = {"errors": [{"field": "caption"}]}
    err = CubbyError("CUSTOM", "自定义错误", details=details, status=418)
    assert err.status == 418
    assert err.details == details
    details["extra"] = "outside"
    assert "extra" not in err.details


def test_unknown_code_defaults_to_500() -> None:
    err = CubbyError("UNKNOWN_CODE", "未知错误")
    assert err.status == 500


def test_error_is_exception() -> None:
    with pytest.raises(CubbyError):
        raise CubbyError("NOT_FOUND", "不存在")
