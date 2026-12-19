"""请求鉴权解析：Bearer 令牌与 Cookie 会话；来源 IP 不参与授权判定（docs/03 §6、docs/04 §4）。"""

from __future__ import annotations

import hmac
from dataclasses import dataclass

from cubby_library.auth.keys import cookie_signing_key
from cubby_library.auth.principal import Principal, token_principal
from cubby_library.auth.session import decode_session_cookie, secret_fingerprint, session_unauthorized
from cubby_library.auth.tokens import TokenService
from cubby_library.errors import CubbyError


@dataclass(frozen=True)
class RequestCredentials:
    """一次请求携带的凭证；`client_host` 仅作来源记录，不再决定是否为主人。"""

    client_host: str | None
    authorization: str | None
    cookie: str | None


def _unauthorized() -> CubbyError:
    return CubbyError("UNAUTHORIZED", "未授权或令牌已失效", hint="登录或提供 Authorization: Bearer <token>")


def _bearer_secret(authorization: str) -> str | None:
    parts = authorization.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    secret = parts[1].strip()
    return secret or None


def _from_bearer(token_service: TokenService, authorization: str) -> Principal:
    secret = _bearer_secret(authorization)
    if secret is None:
        raise _unauthorized()
    record = token_service.authenticate_secret(secret)
    if record is None:
        raise _unauthorized()
    return token_principal(record)


def _from_cookie(
    token_service: TokenService,
    session_key: bytes,
    cookie: str,
    *,
    now: float | None,
) -> Principal:
    cookie_key = cookie_signing_key(session_key)
    session = decode_session_cookie(cookie_key, cookie, now=now)
    record = token_service.get_active(session.token_id)
    if record is None:
        raise session_unauthorized()
    expected = secret_fingerprint(cookie_key, record.token_id, record.secret)
    if not hmac.compare_digest(expected, session.fingerprint):
        raise session_unauthorized()
    return token_principal(record)


def resolve_principal(
    token_service: TokenService,
    session_key: bytes,
    credentials: RequestCredentials,
    *,
    now: float | None = None,
    allow_cookie: bool = True,
) -> Principal:
    """按凭证解析认证主体：Bearer 优先于 Cookie，未携带有效凭证一律 UNAUTHORIZED。"""
    if credentials.authorization is not None:
        return _from_bearer(token_service, credentials.authorization)
    if allow_cookie and credentials.cookie:
        return _from_cookie(token_service, session_key, credentials.cookie, now=now)
    raise _unauthorized()
