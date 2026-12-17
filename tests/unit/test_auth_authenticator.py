from __future__ import annotations

from pathlib import Path

import pytest

from cubby_library.auth.authenticator import RequestCredentials, resolve_principal
from cubby_library.auth.keys import cookie_signing_key
from cubby_library.auth.session import issue_session_cookie
from cubby_library.auth.tokens import TokenService
from cubby_library.errors import CubbyError
from cubby_library.storage.db import migrate

SESSION_KEY = b"s" * 64


def _service(tmp_path: Path) -> TokenService:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    return TokenService(db_path)


def test_loopback_is_host_even_with_bad_credentials(tmp_path: Path) -> None:
    service = _service(tmp_path)
    for host in ("127.0.0.1", "::1", "[::1]", "::ffff:127.0.0.1"):
        principal = resolve_principal(
            service,
            SESSION_KEY,
            RequestCredentials(client_host=host, authorization="Bearer invalid", cookie="bad"),
            now=1000,
        )
        assert principal.is_host is True
        assert principal.actor == "本机"


def test_lan_missing_credentials_unauthorized(tmp_path: Path) -> None:
    service = _service(tmp_path)
    for credentials in (
        RequestCredentials(None, None, None),
        RequestCredentials("192.168.1.10", None, None),
        RequestCredentials("192.168.1.10", None, ""),
    ):
        with pytest.raises(CubbyError) as excinfo:
            resolve_principal(service, SESSION_KEY, credentials, now=1000)
        assert excinfo.value.code == "UNAUTHORIZED"


def test_bearer_authentication_and_failures(tmp_path: Path) -> None:
    service = _service(tmp_path)
    token = service.create({"name": "读写", "permission": "write"})
    principal = resolve_principal(
        service,
        SESSION_KEY,
        RequestCredentials("192.168.1.10", f"Bearer {token.secret}", None),
        now=1000,
    )
    assert principal.is_host is False
    assert principal.name == "读写"
    assert principal.permission == "write"
    assert principal.token_id == token.token_id
    active = service.get_active(token.token_id)
    assert active is not None and active.last_used_at is not None

    lower = resolve_principal(
        service,
        SESSION_KEY,
        RequestCredentials("192.168.1.10", f"bearer   {token.secret}  ", None),
        now=1000,
    )
    assert lower.name == "读写"

    for header in ("Basic abc", "Bearer", "Bearer   ", "", "Token " + token.secret, f"Bearer {token.secret}x"):
        with pytest.raises(CubbyError) as excinfo:
            resolve_principal(
                service,
                SESSION_KEY,
                RequestCredentials("192.168.1.10", header, None),
                now=1000,
            )
        assert excinfo.value.code == "UNAUTHORIZED"

    service.update(token.token_id, {"enabled": False})
    with pytest.raises(CubbyError) as excinfo:
        resolve_principal(
            service,
            SESSION_KEY,
            RequestCredentials("192.168.1.10", f"Bearer {token.secret}", None),
            now=1000,
        )
    assert excinfo.value.code == "UNAUTHORIZED"


def test_cookie_session_and_immediate_status_changes(tmp_path: Path) -> None:
    service = _service(tmp_path)
    token = service.create({"name": "同事", "permission": "write"})
    cookie_key = cookie_signing_key(SESSION_KEY)
    cookie = issue_session_cookie(cookie_key, token.token_id, now=1000)
    creds = RequestCredentials("192.168.1.10", None, cookie)
    principal = resolve_principal(service, SESSION_KEY, creds, now=1001)
    assert (principal.name, principal.permission, principal.token_id) == ("同事", "write", token.token_id)

    # 降权立即生效
    service.update(token.token_id, {"permission": "read"})
    downgraded = resolve_principal(service, SESSION_KEY, creds, now=1002)
    assert downgraded.permission == "read"
    # 改名立即生效
    service.update(token.token_id, {"name": "新名字"})
    renamed = resolve_principal(service, SESSION_KEY, creds, now=1003)
    assert renamed.name == "新名字"
    # 停用立即失效
    service.update(token.token_id, {"enabled": False})
    with pytest.raises(CubbyError) as excinfo:
        resolve_principal(service, SESSION_KEY, creds, now=1004)
    assert excinfo.value.code == "UNAUTHORIZED"
    # 重新启用后旧会话恢复（仍受会话过期约束）
    service.update(token.token_id, {"enabled": True})
    restored = resolve_principal(service, SESSION_KEY, creds, now=1005)
    assert restored.token_id == token.token_id
    # 删除立即失效
    service.delete(token.token_id)
    with pytest.raises(CubbyError) as excinfo:
        resolve_principal(service, SESSION_KEY, creds, now=1006)
    assert excinfo.value.code == "UNAUTHORIZED"


def test_cookie_errors_and_bearer_precedence(tmp_path: Path) -> None:
    service = _service(tmp_path)
    token = service.create({"name": "同事", "permission": "read"})
    other = service.create({"name": "其他", "permission": "write"})
    cookie_key = cookie_signing_key(SESSION_KEY)
    cookie = issue_session_cookie(cookie_key, token.token_id, now=1000)
    creds = RequestCredentials("192.168.1.10", None, cookie)

    expired = issue_session_cookie(cookie_key, token.token_id, now=1000, ttl_seconds=5)
    with pytest.raises(CubbyError) as excinfo:
        resolve_principal(service, SESSION_KEY, RequestCredentials("ip", None, expired), now=1005)
    assert excinfo.value.code == "UNAUTHORIZED"
    forged = issue_session_cookie(cookie_signing_key(b"x" * 64), token.token_id, now=1000)
    with pytest.raises(CubbyError):
        resolve_principal(service, SESSION_KEY, RequestCredentials("ip", None, forged), now=1001)
    # /mcp 等仅 Bearer 场景拒绝 Cookie
    with pytest.raises(CubbyError) as excinfo:
        resolve_principal(service, SESSION_KEY, creds, now=1001, allow_cookie=False)
    assert excinfo.value.code == "UNAUTHORIZED"
    # 存在 Authorization 时优先按 Bearer 处理，不回落 Cookie
    with pytest.raises(CubbyError) as excinfo:
        resolve_principal(
            service,
            SESSION_KEY,
            RequestCredentials("ip", "Bearer invalid", cookie),
            now=1001,
        )
    assert excinfo.value.code == "UNAUTHORIZED"
    bearer_principal = resolve_principal(
        service,
        SESSION_KEY,
        RequestCredentials("ip", f"Bearer {other.secret}", cookie),
        now=1001,
    )
    assert bearer_principal.name == "其他"
    assert bearer_principal.permission == "write"
