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


def test_loopback_without_valid_credentials_is_unauthorized(tmp_path: Path) -> None:
    service = _service(tmp_path)
    for host in ("127.0.0.1", "::1", "[::1]", "::ffff:127.0.0.1"):
        for credentials in (
            RequestCredentials(host, None, None),
            RequestCredentials(host, "Bearer invalid", None),
            RequestCredentials(host, None, "bad"),
        ):
            with pytest.raises(CubbyError) as excinfo:
                resolve_principal(service, SESSION_KEY, credentials, now=1000)
            assert excinfo.value.code == "UNAUTHORIZED"


def test_builtin_host_token_is_the_only_host_principal(tmp_path: Path) -> None:
    service = _service(tmp_path)
    host_record = service.ensure_host_token()
    bearer = resolve_principal(
        service,
        SESSION_KEY,
        RequestCredentials("127.0.0.1", f"Bearer {host_record.secret}", None),
        now=1000,
    )
    assert bearer.is_host is True and bearer.actor == "本机" and bearer.token_id == host_record.token_id
    cookie_key = cookie_signing_key(SESSION_KEY)
    cookie = issue_session_cookie(cookie_key, host_record.token_id, secret=host_record.secret, now=1000)
    via_cookie = resolve_principal(service, SESSION_KEY, RequestCredentials("127.0.0.1", None, cookie), now=1001)
    assert via_cookie.is_host is True and via_cookie.actor == "本机"
    # 主人令牌按凭证判定，不依赖来源 IP
    remote = resolve_principal(
        service,
        SESSION_KEY,
        RequestCredentials("192.168.1.10", f"Bearer {host_record.secret}", None),
        now=1002,
    )
    assert remote.is_host is True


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
    cookie = issue_session_cookie(cookie_key, token.token_id, secret=token.secret, now=1000)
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


def test_reset_invalidates_existing_cookies_and_old_bearer(tmp_path: Path) -> None:
    service = _service(tmp_path)
    token = service.create({"name": "同事", "permission": "write"})
    cookie_key = cookie_signing_key(SESSION_KEY)
    cookie = issue_session_cookie(cookie_key, token.token_id, secret=token.secret, now=1000)
    creds = RequestCredentials("192.168.1.10", None, cookie)
    assert resolve_principal(service, SESSION_KEY, creds, now=1001).name == "同事"

    reset = service.reset(token.token_id)
    assert reset.secret != token.secret
    with pytest.raises(CubbyError) as excinfo:
        resolve_principal(service, SESSION_KEY, creds, now=1002)
    assert excinfo.value.code == "UNAUTHORIZED"
    with pytest.raises(CubbyError) as excinfo:
        resolve_principal(
            service, SESSION_KEY, RequestCredentials("192.168.1.10", f"Bearer {token.secret}", None), now=1002
        )
    assert excinfo.value.code == "UNAUTHORIZED"
    fresh = issue_session_cookie(cookie_key, reset.token_id, secret=reset.secret, now=1002)
    assert (
        resolve_principal(service, SESSION_KEY, RequestCredentials("192.168.1.10", None, fresh), now=1003).name
        == "同事"
    )


def test_cookie_errors_and_bearer_precedence(tmp_path: Path) -> None:
    service = _service(tmp_path)
    token = service.create({"name": "同事", "permission": "read"})
    other = service.create({"name": "其他", "permission": "write"})
    cookie_key = cookie_signing_key(SESSION_KEY)
    cookie = issue_session_cookie(cookie_key, token.token_id, secret=token.secret, now=1000)
    creds = RequestCredentials("192.168.1.10", None, cookie)

    expired = issue_session_cookie(cookie_key, token.token_id, secret=token.secret, now=1000, ttl_seconds=5)
    with pytest.raises(CubbyError) as excinfo:
        resolve_principal(service, SESSION_KEY, RequestCredentials("ip", None, expired), now=1005)
    assert excinfo.value.code == "UNAUTHORIZED"
    forged = issue_session_cookie(cookie_signing_key(b"x" * 64), token.token_id, secret=token.secret, now=1000)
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
