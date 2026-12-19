from __future__ import annotations

import json

import pytest

from cubby_library.auth.encoding import encode_signed_payload
from cubby_library.auth.session import (
    SESSION_TTL_SECONDS,
    decode_session_cookie,
    issue_session_cookie,
    secret_fingerprint,
)
from cubby_library.errors import CubbyError

KEY = b"session-key-" + b"0" * 20
OTHER_KEY = b"other-session-key-" + b"0" * 16
SECRET = "cb_" + "a" * 43
OTHER_SECRET = "cb_" + "b" * 43


def _expect_unauthorized(value: str, key: bytes = KEY, now: float = 1000) -> None:
    with pytest.raises(CubbyError) as excinfo:
        decode_session_cookie(key, value, now=now)
    assert excinfo.value.code == "UNAUTHORIZED"


def test_session_cookie_roundtrip() -> None:
    value = issue_session_cookie(KEY, "tok_abcdef123456", secret=SECRET, now=1000)
    session = decode_session_cookie(KEY, value, now=1000)
    assert session.token_id == "tok_abcdef123456"
    assert session.exp == 1000 + SESSION_TTL_SECONDS
    assert session.fingerprint == secret_fingerprint(KEY, "tok_abcdef123456", SECRET)
    assert decode_session_cookie(KEY, value, now=1000 + SESSION_TTL_SECONDS - 1).token_id == "tok_abcdef123456"
    with pytest.raises(CubbyError) as excinfo:
        issue_session_cookie(KEY, "", secret=SECRET)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError) as excinfo:
        issue_session_cookie(KEY, "tok_x", secret=SECRET, ttl_seconds=0)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError) as excinfo:
        issue_session_cookie(KEY, "tok_x", secret=SECRET, ttl_seconds=True)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    for bad_secret in ("", 123, None):
        with pytest.raises(CubbyError) as excinfo:
            issue_session_cookie(KEY, "tok_x", secret=bad_secret)  # type: ignore[arg-type]
        assert excinfo.value.code == "INVALID_ARGUMENT"
    future = issue_session_cookie(KEY, "tok_future", secret=SECRET, now=4_000_000_000)
    assert decode_session_cookie(KEY, future).token_id == "tok_future"


def test_fingerprint_is_bound_to_secret_and_token_id() -> None:
    base = secret_fingerprint(KEY, "tok_1", SECRET)
    assert base == secret_fingerprint(KEY, "tok_1", SECRET)
    assert base != secret_fingerprint(KEY, "tok_1", OTHER_SECRET)
    assert base != secret_fingerprint(KEY, "tok_2", SECRET)
    assert base != secret_fingerprint(OTHER_KEY, "tok_1", SECRET)
    with pytest.raises(CubbyError) as excinfo:
        secret_fingerprint(KEY, "", SECRET)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError) as excinfo:
        secret_fingerprint(KEY, "tok_1", "")
    assert excinfo.value.code == "INVALID_ARGUMENT"


def test_session_cookie_rejects_tamper_and_expiry() -> None:
    value = issue_session_cookie(KEY, "tok_abcdef123456", secret=SECRET, now=1000)
    _expect_unauthorized(value, now=1000 + SESSION_TTL_SECONDS)
    _expect_unauthorized(value, key=OTHER_KEY)
    segment, signature = value.split(".", 1)
    flipped = "A" if signature[-1] != "A" else "B"
    for bad in ("", "no-dot", "a.b.c", f"{segment}.{signature[:-1]}{flipped}", f".{signature}", f"{segment}."):
        _expect_unauthorized(bad)


def test_session_cookie_rejects_signed_invalid_payloads() -> None:
    def signed(payload: object) -> str:
        return encode_signed_payload(KEY, json.dumps(payload))

    for payload in (
        [],
        {"token_id": "tok_1"},
        {"token_id": "tok_1", "exp": 2000},
        {"token_id": "tok_1", "exp": 2000, "fp": ""},
        {"token_id": "tok_1", "exp": 2000, "fp": 123},
        {"token_id": "tok_1", "exp": 2000, "fp": "fp", "extra": 1},
        {"token_id": "", "exp": 2000, "fp": "fp"},
        {"token_id": 123, "exp": 2000, "fp": "fp"},
        {"token_id": "tok_1", "exp": True, "fp": "fp"},
        {"token_id": "tok_1", "exp": 0, "fp": "fp"},
        {"token_id": "tok_1", "exp": "2000", "fp": "fp"},
    ):
        _expect_unauthorized(signed(payload))
    broken = encode_signed_payload(KEY, "not-json")
    _expect_unauthorized(broken)
