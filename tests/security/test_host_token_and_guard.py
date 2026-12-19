"""安全测试：内置本机主人令牌、会话指纹失效、Host/Origin 防护与启动注入。"""

from __future__ import annotations

import types
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from cubby_library.auth.session import SESSION_COOKIE_NAME
from cubby_library.interfaces import cli, cli_remote
from cubby_library.interfaces.context import build_context
from cubby_library.interfaces.rest.app import create_app
from tests.helpers import auth_headers, create_token, harness, host_headers, make_home


def _anonymous(main: Any, *, host: str = "127.0.0.1", headers: dict[str, str] | None = None) -> TestClient:
    return TestClient(main.app, base_url="http://127.0.0.1", client=(host, 50000), headers=headers)


def test_loopback_requires_credentials_and_spoofed_headers_do_not_grant_host(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, _files):
        anonymous = _anonymous(main)
        forged = _anonymous(
            main,
            headers={"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1", "Forwarded": "for=127.0.0.1"},
        )
        try:
            for client in (anonymous, forged):
                assert client.get("/api/health").status_code == 401
                ping = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
                assert ping.status_code == 401
            # 携带伪造代理头的局域网直连也不会被当成主人
            lan = _anonymous(
                main,
                host="192.168.1.20",
                headers={"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1"},
            )
            try:
                reader = create_token(main, "reader", "read")
                headers = auth_headers(reader)
                assert lan.get("/api/health", headers=headers).status_code == 200
                denied = lan.get("/api/tokens", headers=headers)
                assert denied.status_code == 403
                assert denied.json()["error"]["details"]["reason"] == "host_only"
                assert lan.post("/api/vector/reindex", headers=headers).status_code == 403
            finally:
                lan.close()
        finally:
            anonymous.close()
            forged.close()


def test_builtin_host_token_is_unique_and_protected(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, _files):
        first = ctx.token_service.ensure_host_token()
        second = ctx.token_service.ensure_host_token()
        assert first.token_id == second.token_id and first.secret == second.secret and first.is_host is True
        items = main.get("/api/tokens").json()["items"]
        host_items = [item for item in items if item["is_host"]]
        assert len(host_items) == 1
        host = host_items[0]
        assert host["name"] == "本机" and host["permission"] == "write" and host["enabled"] is True
        assert "secret" not in host and host["secret_masked"] == "cb_••••••••"
        host_id = host["token_id"]
        for payload in ({"name": "改名"}, {"enabled": False}, {"permission": "read"}):
            response = main.patch(f"/api/tokens/{host_id}", json=payload)
            assert response.status_code == 403, payload
            assert response.json()["error"]["details"]["reason"] == "host_token"
        deleted = main.delete(f"/api/tokens/{host_id}")
        assert deleted.status_code == 403
        assert deleted.json()["error"]["details"]["reason"] == "host_token"
        # 普通令牌拿不到主人身份与管理权限
        reader = create_token(main, "reader", "read")
        headers = auth_headers(reader)
        denied = main.get("/api/tokens", headers=headers)
        assert denied.status_code == 403 and denied.json()["error"]["details"]["reason"] == "host_only"
        session = main.get("/api/session", headers=headers)
        assert session.status_code == 200 and session.json()["is_host"] is False
        reader_anonymous = _anonymous(main)
        try:
            cfg = reader_anonymous.get("/api/config", headers=headers)
            assert cfg.status_code == 200 and cfg.json()["is_host"] is False
            assert reader_anonymous.get("/api/config").json()["is_host"] is False
            assert reader_anonymous.get("/api/config", headers=host_headers(ctx)).json()["is_host"] is True
        finally:
            reader_anonymous.close()


def test_session_cookie_carries_secret_fingerprint_and_reset_revokes_all(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, _files):
        old_secret = ctx.token_service.ensure_host_token().secret
        host_id = ctx.token_service.ensure_host_token().token_id
        cookie_client = _anonymous(main)
        try:
            login = cookie_client.post("/api/login", json={"token": old_secret})
            assert login.status_code == 200 and login.json()["is_host"] is True
            set_cookie = login.headers.get("set-cookie", "")
            assert SESSION_COOKIE_NAME in set_cookie
            assert "httponly" in set_cookie.lower() and "samesite=strict" in set_cookie.lower()
            session = cookie_client.get("/api/session")
            assert session.status_code == 200
            assert session.json() == {"is_host": True, "name": "本机", "actor": "本机", "permission": "write"}
            raw_cookie = cookie_client.cookies.get(SESSION_COOKIE_NAME)
            assert raw_cookie is not None
            # 伪造/篡改 cookie 被拒
            tampered = raw_cookie[:-2] + ("A" if raw_cookie[-1] != "A" else "B")
            forged_cookie = _anonymous(main, headers={"Cookie": f"{SESSION_COOKIE_NAME}={tampered}"})
            try:
                assert forged_cookie.get("/api/session").status_code == 401
            finally:
                forged_cookie.close()

            reset = main.post(f"/api/tokens/{host_id}/reset")
            assert reset.status_code == 200
            updated = reset.json()
            assert updated["is_host"] is True and updated["secret"] != old_secret
            # 旧 Cookie 与旧 Bearer 立即失效
            assert cookie_client.get("/api/session").status_code == 401
            old_bearer = _anonymous(main, headers={"Authorization": f"Bearer {old_secret}"})
            new_bearer = _anonymous(main, headers={"Authorization": f"Bearer {updated['secret']}"})
            try:
                assert old_bearer.get("/api/session").status_code == 401
                assert new_bearer.get("/api/session").json()["is_host"] is True
            finally:
                old_bearer.close()
                new_bearer.close()
            # 新令牌可重新登录并拿到可用 Cookie
            relogin = cookie_client.post("/api/login", json={"token": updated["secret"]})
            assert relogin.status_code == 200 and relogin.json()["is_host"] is True
            assert cookie_client.get("/api/session").status_code == 200
        finally:
            cookie_client.close()
    # 普通令牌重置同样让它的旧会话失效，但不影响主人
    with harness(home) as (ctx, main, _files):
        worker = create_token(main, "worker", "write")
        worker_cookie = _anonymous(main)
        try:
            assert worker_cookie.post("/api/login", json={"token": worker["secret"]}).status_code == 200
            assert worker_cookie.get("/api/session").json()["is_host"] is False
            host_id2 = ctx.token_service.ensure_host_token().token_id
            assert main.post(f"/api/tokens/{worker['token_id']}/reset").status_code == 200
            assert worker_cookie.get("/api/session").status_code == 401
            assert main.post(f"/api/tokens/{host_id2}/reset").status_code == 200
            # 重置主人令牌后，连原先的主人 Bearer 也立即失效，必须用新明文
            assert main.get("/api/session").status_code == 401
            fresh = _anonymous(main, headers=host_headers(ctx))
            try:
                assert fresh.get("/api/session").status_code == 200
            finally:
                fresh.close()
        finally:
            worker_cookie.close()


def test_request_guard_host_allowlist_and_cross_site_writes(tmp_path: Path) -> None:
    home = make_home(tmp_path, config={"server": {"open_browser": False, "public_host": "cubby.example:8765"}})
    ctx = build_context(home)
    app = create_app(context=ctx)
    headers = host_headers(ctx)
    evil = TestClient(app, base_url="http://evil.example", client=("127.0.0.1", 50000), headers=headers)
    public = TestClient(app, base_url="http://cubby.example:8765", client=("192.168.1.9", 50000), headers=headers)
    local = TestClient(app, base_url="http://localhost:8765", client=("127.0.0.1", 50000), headers=headers)
    try:
        blocked = evil.get("/api/config")
        assert blocked.status_code == 403
        assert blocked.json()["error"]["details"]["reason"] == "host_not_allowed"
        # Host 白名单在鉴权之前生效，匿名请求也拿不到任何信息
        assert evil.get("/api/health").status_code == 403
        assert public.get("/api/config").json()["is_host"] is True
        assert local.get("/api/config").json()["is_host"] is True
        # 子域/后缀伪装域名不放行
        sneaky = TestClient(app, base_url="http://cubby.example.evil.test", client=("127.0.0.1", 50000))
        try:
            assert sneaky.get("/api/config").status_code == 403
        finally:
            sneaky.close()

        writer = create_token(local, "writer", "write")
        # 跨站 Origin 的写请求被拒
        cross = local.post("/api/login", json={"token": writer["secret"]}, headers={"Origin": "http://evil.example"})
        assert cross.status_code == 403
        assert cross.json()["error"]["details"]["reason"] == "cross_site"
        assert local.post("/api/login", json={"token": writer["secret"]}, headers={"Origin": "null"}).status_code == 403
        no_origin_cross = local.post(
            "/api/login", json={"token": writer["secret"]}, headers={"Sec-Fetch-Site": "cross-site"}
        )
        assert no_origin_cross.status_code == 403
        assert no_origin_cross.json()["error"]["details"]["reason"] == "cross_site"
        # 同源 Origin / Sec-Fetch-Site same-origin / 无头（CLI 等非浏览器客户端）通过
        same = local.post("/api/login", json={"token": writer["secret"]}, headers={"Origin": "http://localhost:8765"})
        assert same.status_code == 200
        same_fetch = local.post(
            "/api/login", json={"token": writer["secret"]}, headers={"Sec-Fetch-Site": "same-origin"}
        )
        assert same_fetch.status_code == 200
        none_fetch = local.post("/api/login", json={"token": writer["secret"]}, headers={"Sec-Fetch-Site": "none"})
        assert none_fetch.status_code == 200
        # 读请求不受跨站 Origin 限制（本服务数据只读端点仍要求凭证）
        assert local.get("/api/config", headers={"Origin": "http://evil.example"}).status_code == 200
    finally:
        evil.close()
        public.close()
        local.close()
        ctx.close()


def test_host_token_page_and_launch_injection(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, _files):
        html = main.get("/")
        assert html.status_code == 200
        body = html.text
        assert "本机内置令牌" in body and "复制 MCP 配置" in body
        assert "host-token" in body and "replaceState" in body
        assert "确认重置本机内置令牌" in body
        assert "本机主人" not in body
        url = cli.host_login_url(cli._browser_url("127.0.0.1", 8765), ctx.token_service.ensure_host_token().secret)
        assert url.startswith("http://127.0.0.1:8765/#host-token=cb_")
        assert ctx.token_service.ensure_host_token().secret not in url.split("#", 1)[0]


def test_local_cli_resolves_host_token_automatically(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    no_db = types.SimpleNamespace(server=None, token=None, home=str(home))
    assert cli_remote._resolve_server(no_db) == ("http://127.0.0.1:8765", None)
    ctx = build_context(home)
    try:
        secret = ctx.token_service.ensure_host_token().secret
    finally:
        ctx.close()
    args = types.SimpleNamespace(server=None, token=None, home=str(home))
    assert cli_remote._resolve_server(args) == ("http://127.0.0.1:8765", secret)
    explicit_token = types.SimpleNamespace(server=None, token="cb_explicit", home=str(home))
    assert cli_remote._resolve_server(explicit_token) == ("http://127.0.0.1:8765", "cb_explicit")
    remote = types.SimpleNamespace(server="http://192.168.1.50:8765", token=None, home=str(home))
    assert cli_remote._resolve_server(remote) == ("http://192.168.1.50:8765", None)


@pytest.mark.parametrize(
    ("host", "expected_url"),
    [
        ("127.0.0.1", "http://127.0.0.1:8877"),
        ("0.0.0.0", "http://127.0.0.1:8877"),
        ("::", "http://127.0.0.1:8877"),
        ("localhost", "http://localhost:8877"),
        ("192.168.1.20", "http://192.168.1.20:8877"),
        ("::1", "http://[::1]:8877"),
        ("[::1]", "http://[::1]:8877"),
    ],
)
def test_local_cli_follows_configured_server_host(tmp_path: Path, host: str, expected_url: str) -> None:
    home = make_home(tmp_path, config={"server": {"host": host, "port": 8877}})
    args = types.SimpleNamespace(server=None, token=None, home=str(home))
    assert cli_remote._resolve_server(args) == (expected_url, None)
    # 显式 --server 仍只连接指定地址，不自动附带本机主人令牌
    explicit = types.SimpleNamespace(server="127.0.0.1:8877", token=None, home=str(home))
    assert cli_remote._resolve_server(explicit) == ("http://127.0.0.1:8877", None)
