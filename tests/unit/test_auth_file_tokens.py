from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from cubby_library.auth.encoding import encode_signed_payload
from cubby_library.auth.file_tokens import (
    FILE_TOKEN_TTL_SECONDS,
    JtiRegistry,
    compute_upload_max_bytes,
    issue_file_token,
    verify_file_token,
)
from cubby_library.errors import CubbyError

KEY = b"file-token-key-" + b"0" * 18
IMAGE_KEY = "images/2026/01/abcdef012345.png"
PREVIEW_KEY = "previews/2026/01/abcdef012345.jpg"
PROXY_KEY = "proxies/2026/01/abcdef012345.mp4"


def _expect_code(code: str, func: object, *args: object, **kwargs: object) -> CubbyError:
    with pytest.raises(CubbyError) as excinfo:
        func(*args, **kwargs)  # type: ignore[operator]
    assert excinfo.value.code == code
    return excinfo.value


def _sign_payload(payload: object, key: bytes = KEY) -> str:
    return encode_signed_payload(key, json.dumps(payload, ensure_ascii=False))


def _valid_payload() -> dict[str, object]:
    return {
        "purpose": "asset",
        "object_key": IMAGE_KEY,
        "mime": "image/png",
        "max_bytes": 2048,
        "exp": 2000,
        "jti": "jti-1",
        "op": "upload",
    }


def test_compute_upload_max_bytes() -> None:
    assert compute_upload_max_bytes(0) == 2048
    assert compute_upload_max_bytes(1024) == 2048
    assert compute_upload_max_bytes(2048) == 3072
    assert compute_upload_max_bytes(5000) == 6024
    for bad in (-1, True, "5", 1.5):
        _expect_code("INVALID_ARGUMENT", compute_upload_max_bytes, bad)


def test_issue_and_verify_upload_and_download() -> None:
    token = issue_file_token(
        KEY,
        purpose="asset",
        object_key=IMAGE_KEY,
        mime="image/png",
        max_bytes=2048,
        op="upload",
        now=1000,
        jti="jti-upload",
    )
    payload = verify_file_token(KEY, token, op="upload", now=1000.5)
    assert payload.purpose == "asset"
    assert payload.object_key == IMAGE_KEY
    assert payload.mime == "image/png"
    assert payload.max_bytes == 2048
    assert payload.exp == 1000 + FILE_TOKEN_TTL_SECONDS
    assert payload.jti == "jti-upload"
    assert payload.op == "upload"
    assert verify_file_token(KEY, token, now=1500).op == "upload"

    download = issue_file_token(
        KEY,
        purpose="preview",
        object_key=PREVIEW_KEY,
        mime="image/jpeg",
        max_bytes=1024,
        op="download",
        now=2000,
    )
    download_payload = verify_file_token(KEY, download, op="download", now=2000)
    assert download_payload.purpose == "preview"
    assert download_payload.exp == 2000 + FILE_TOKEN_TTL_SECONDS
    assert download_payload.jti
    # 未指定 now 时使用真实时间；用 far-future exp 的令牌验证
    future = issue_file_token(
        KEY,
        purpose="proxy",
        object_key=PROXY_KEY,
        mime="video/mp4",
        max_bytes=4096,
        op="download",
        now=4_000_000_000,
    )
    assert verify_file_token(KEY, future, op="download").purpose == "proxy"


def test_issue_validation_errors() -> None:
    common = {"object_key": IMAGE_KEY, "mime": "image/png", "max_bytes": 2048, "op": "upload"}
    _expect_code("INVALID_ARGUMENT", issue_file_token, KEY, purpose="bad", **common)
    _expect_code("INVALID_ARGUMENT", issue_file_token, KEY, purpose="asset", **{**common, "op": "bad"})
    _expect_code("INVALID_ARGUMENT", issue_file_token, KEY, purpose="asset", **{**common, "ttl_seconds": 0})
    _expect_code("INVALID_ARGUMENT", issue_file_token, KEY, purpose="asset", **{**common, "ttl_seconds": True})
    _expect_code("INVALID_ARGUMENT", issue_file_token, KEY, purpose="asset", **{**common, "max_bytes": 0})
    _expect_code("INVALID_ARGUMENT", issue_file_token, KEY, purpose="asset", **{**common, "max_bytes": True})
    _expect_code("INVALID_ARGUMENT", issue_file_token, KEY, purpose="asset", **{**common, "jti": ""})
    _expect_code(
        "INVALID_ARGUMENT",
        issue_file_token,
        KEY,
        purpose="asset",
        object_key=PREVIEW_KEY,
        mime="image/png",
        max_bytes=2048,
        op="upload",
    )
    _expect_code(
        "UNSUPPORTED_MEDIA",
        issue_file_token,
        KEY,
        purpose="asset",
        object_key=IMAGE_KEY,
        mime="image/jpeg",
        max_bytes=2048,
        op="upload",
    )
    _expect_code(
        "UNSUPPORTED_MEDIA",
        issue_file_token,
        KEY,
        purpose="asset",
        object_key=IMAGE_KEY,
        mime="text/plain",
        max_bytes=2048,
        op="upload",
    )


def test_verify_rejects_tamper_expiry_op_and_wrong_key() -> None:
    token = issue_file_token(
        KEY,
        purpose="asset",
        object_key=IMAGE_KEY,
        mime="image/png",
        max_bytes=2048,
        op="upload",
        now=1000,
        jti="jti-verify",
    )
    segment, signature = token.split(".", 1)
    flipped = "A" if signature[-1] != "A" else "B"
    _expect_code("UNAUTHORIZED", verify_file_token, KEY, token, now=1000 + FILE_TOKEN_TTL_SECONDS)
    _expect_code("UNAUTHORIZED", verify_file_token, KEY, token, op="download", now=1000)
    _expect_code("UNAUTHORIZED", verify_file_token, KEY, f"{segment}.{signature[:-1]}{flipped}", now=1000)
    for bad in ("", "no-dot", "a.b.c", f".{signature}", f"{segment}.", None):
        _expect_code("UNAUTHORIZED", verify_file_token, KEY, bad, now=1000)
    with pytest.raises(CubbyError) as excinfo:
        verify_file_token(b"wrong-key-" + b"0" * 22, token, now=1000)
    assert excinfo.value.code == "UNAUTHORIZED"


def test_verify_rejects_bad_payload_fields() -> None:
    cases: list[object] = [
        [],
        {"purpose": "asset"},
        {**_valid_payload(), "extra": 1},
        {**_valid_payload(), "purpose": "bad"},
        {**_valid_payload(), "op": "delete"},
        {**_valid_payload(), "object_key": ""},
        {**_valid_payload(), "mime": ""},
        {**_valid_payload(), "max_bytes": True},
        {**_valid_payload(), "max_bytes": 0},
        {**_valid_payload(), "exp": True},
        {**_valid_payload(), "exp": 0},
        {**_valid_payload(), "jti": ""},
    ]
    for payload in cases:
        token = _sign_payload(payload)
        _expect_code("UNAUTHORIZED", verify_file_token, KEY, token, now=1000)
    # 载荷 JSON 损坏（签名正确但内容不是 JSON）
    broken = encode_signed_payload(KEY, "not-json")
    _expect_code("UNAUTHORIZED", verify_file_token, KEY, broken, now=1000)


def test_verify_validates_object_key_and_mime_after_expiry() -> None:
    payload = {**_valid_payload(), "object_key": "../escape.png"}
    _expect_code("INVALID_ARGUMENT", verify_file_token, KEY, _sign_payload(payload), now=1000)
    mismatched = {**_valid_payload(), "mime": "text/plain"}
    _expect_code("UNSUPPORTED_MEDIA", verify_file_token, KEY, _sign_payload(mismatched), now=1000)
    wrong_dir = {**_valid_payload(), "purpose": "preview", "object_key": IMAGE_KEY, "mime": "image/png"}
    _expect_code("INVALID_ARGUMENT", verify_file_token, KEY, _sign_payload(wrong_dir), now=1000)


def test_jti_registry_single_use_and_prune() -> None:
    registry = JtiRegistry()
    assert registry.consume("j1", 100, now=10) is True
    assert registry.consume("j1", 100, now=20) is False
    assert registry.consume("j2", 100, now=20) is True
    # 过期条目清理后同名 jti 可重新登记（旧令牌本身已过期，由签名过期校验拦截）
    assert registry.consume("j1", 200, now=100) is True
    assert registry.consume("j1", 200, now=150) is False


def test_jti_registry_concurrent_single_use() -> None:
    registry = JtiRegistry()

    def attempt(_index: int) -> bool:
        return registry.consume("same", 1000, now=0)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(32)))
    assert results.count(True) == 1
