"""登录 Cookie `cubby_session` 的签名与校验（docs/03 §6.5）。"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from cubby_library.auth.encoding import b64url_encode, decode_signed_payload, encode_signed_payload, hmac_signature
from cubby_library.errors import CubbyError

SESSION_COOKIE_NAME = "cubby_session"
SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
_SESSION_KEYS = frozenset({"token_id", "exp", "fp"})


@dataclass(frozen=True)
class SessionToken:
    """Cookie 解码结果：token_id、过期时间与 secret 指纹；权限每次请求回库查询。"""

    token_id: str
    exp: int
    fingerprint: str


def session_unauthorized() -> CubbyError:
    return CubbyError("UNAUTHORIZED", "登录会话无效或已过期", hint="请重新登录")


def secret_fingerprint(key: bytes, token_id: str, secret: str) -> str:
    """与当前令牌 secret 绑定的会话指纹：secret 重置后旧 Cookie 自动对不上号。"""
    if not isinstance(token_id, str) or not token_id.strip():
        raise CubbyError("INVALID_ARGUMENT", "token_id 不能为空", details={"field": "token_id"})
    if not isinstance(secret, str) or not secret:
        raise CubbyError("INVALID_ARGUMENT", "secret 不能为空", details={"field": "secret"})
    return b64url_encode(hmac_signature(key, f"{token_id}\n{secret}"))


def issue_session_cookie(
    key: bytes,
    token_id: str,
    *,
    secret: str,
    now: float | None = None,
    ttl_seconds: int = SESSION_TTL_SECONDS,
) -> str:
    """生成会话 Cookie 值：载荷为 {token_id, exp, fp} 的 HMAC-SHA256 签名串。"""
    if not isinstance(token_id, str) or not token_id.strip():
        raise CubbyError("INVALID_ARGUMENT", "token_id 不能为空", details={"field": "token_id"})
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds < 1:
        raise CubbyError("INVALID_ARGUMENT", "ttl_seconds 必须为正整数", details={"field": "ttl_seconds"})
    stamp = int(now if now is not None else time.time())
    payload_json = json.dumps(
        {"exp": stamp + ttl_seconds, "fp": secret_fingerprint(key, token_id, secret), "token_id": token_id},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return encode_signed_payload(key, payload_json)


def decode_session_cookie(key: bytes, value: str, *, now: float | None = None) -> SessionToken:
    """校验 Cookie 签名与有效期；失败统一抛 UNAUTHORIZED。"""
    try:
        payload_json = decode_signed_payload(key, value)
    except ValueError as exc:
        raise session_unauthorized() from exc
    try:
        raw = json.loads(payload_json)
    except json.JSONDecodeError as exc:
        raise session_unauthorized() from exc
    if not isinstance(raw, dict) or set(raw.keys()) != _SESSION_KEYS:
        raise session_unauthorized()
    token_id = raw["token_id"]
    exp = raw["exp"]
    fingerprint = raw["fp"]
    if (
        not isinstance(token_id, str)
        or not token_id
        or isinstance(exp, bool)
        or not isinstance(exp, int)
        or exp <= 0
        or not isinstance(fingerprint, str)
        or not fingerprint
    ):
        raise session_unauthorized()
    current = time.time() if now is None else now
    if current >= exp:
        raise session_unauthorized()
    return SessionToken(token_id=token_id, exp=exp, fingerprint=fingerprint)
