from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from cubby_library import APP_NAME, __version__
from cubby_library.config import load_config
from cubby_library.errors import CubbyError
from cubby_library.interfaces.context import build_context
from cubby_library.interfaces.rest.app import create_app
from cubby_library.storage.audit import list_audit
from cubby_library.storage.db import connect


def _app(tmp_path: Path, *, clock: Any = None) -> Any:
    return create_app(tmp_path / "home", clock=clock)


def _client(app: Any, host: str = "127.0.0.1", *, auth: bool = True) -> TestClient:
    headers: dict[str, str] | None = None
    if host == "127.0.0.1" and auth:
        context = app.state.cubby.context
        headers = {"Authorization": f"Bearer {context.token_service.ensure_host_token().secret}"}
    return TestClient(app, base_url="http://127.0.0.1", client=(host, 50000), headers=headers)


def _create(client: TestClient, name: str, permission: str) -> dict[str, Any]:
    response = client.post("/api/tokens", json={"name": name, "permission": permission})
    assert response.status_code == 201, response.text
    return response.json()


class _MutableClock:
    def __init__(self, value: float = 1000.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


def _audit(home: Path) -> list[Any]:
    conn = connect(home / "data" / "library.db")
    try:
        return list_audit(conn, limit=200)
    finally:
        conn.close()


def test_public_config_hides_paths_and_secrets(tmp_path: Path) -> None:
    app = _app(tmp_path)
    host = _client(app)
    response = host.get("/api/config")
    assert response.status_code == 200
    assert response.json() == {
        "name": APP_NAME,
        "title": "Cubby",
        "version": __version__,
        "is_host": True,
        "mode": "local",
    }
    assert str(tmp_path) not in response.text
    assert "session-secret" not in response.text
    lan = _client(app, "192.168.1.20")
    lan_response = lan.get("/api/config")
    assert lan_response.status_code == 200
    assert lan_response.json()["is_host"] is False
    # 公开页面无需认证
    assert lan.get("/").status_code == 200
    assert lan.get("/health").status_code == 200


def test_host_token_management_flow(tmp_path: Path) -> None:
    app = _app(tmp_path)
    client = _client(app)
    created = _create(client, "  编辑 甲  ", "write")
    assert created["name"] == "编辑 甲"
    assert created["secret"].startswith("cb_")
    assert created["enabled"] is True
    assert created["last_used_at"] is None
    token_id = created["token_id"]

    listed = client.get("/api/tokens")
    assert listed.status_code == 200
    host_item = listed.json()["items"][0]
    assert host_item["name"] == "本机" and host_item["is_host"] is True
    assert "secret" not in host_item and host_item["secret_masked"] == "cb_••••••••"
    assert listed.json()["total"] == 2
    listed_item = listed.json()["items"][1]
    assert "secret" not in listed_item and listed_item["secret_masked"] == "cb_••••••••"
    assert listed_item["token_id"] == token_id and listed_item["name"] == created["name"]

    updated = client.patch(f"/api/tokens/{token_id}", json={"name": "编辑 乙", "permission": "read", "enabled": False})
    assert updated.status_code == 200
    assert updated.json()["name"] == "编辑 乙"
    assert updated.json()["permission"] == "read"
    assert updated.json()["enabled"] is False
    assert "secret" not in updated.json()

    reset = client.post(f"/api/tokens/{token_id}/reset")
    assert reset.status_code == 200
    assert reset.json()["secret"] != created["secret"]
    assert reset.json()["secret"].startswith("cb_")
    assert reset.json()["secret_masked"] == "cb_••••••••"

    blocked = client.get(f"/api/tokens/{token_id}/mcp-config")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "CONFLICT"
    host_cfg = client.get(f"/api/tokens/{host_item['token_id']}/mcp-config")
    assert host_cfg.status_code == 200 and host_cfg.json()["name"] == "本机"
    host_body = host_cfg.json()
    assert host_body["is_local"] is True
    host_block = host_body["config"]["mcpServers"]["cubby"]
    assert host_block["url"] == "http://127.0.0.1:8765/mcp"
    host_secret = app.state.cubby.context.token_service.ensure_host_token().secret
    assert host_block["headers"] == {"Authorization": f"Bearer {host_secret}"}
    assert reset.json()["secret"] not in host_cfg.text

    deleted = client.delete(f"/api/tokens/{token_id}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    remaining = client.get("/api/tokens").json()
    assert remaining["total"] == 1
    assert remaining["items"][0]["token_id"] == host_item["token_id"]
    assert remaining["items"][0]["is_host"] is True
    assert client.get(f"/api/tokens/{token_id}/mcp-config").status_code == 404
    missing = client.delete(f"/api/tokens/{token_id}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"

    entries = _audit(tmp_path / "home")
    actions = [entry.action for entry in reversed(entries)]
    assert actions == ["token.create", "token.update", "token.reset", "token.delete"]
    assert all(entry.actor == "本机" for entry in entries)
    payload = json.dumps([entry.detail for entry in entries], ensure_ascii=False)
    assert created["secret"] not in payload
    assert reset.json()["secret"] not in payload


def test_loopback_requires_valid_credentials(tmp_path: Path) -> None:
    app = _app(tmp_path)
    anonymous = _client(app, auth=False)
    missing = anonymous.get("/api/tokens")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "UNAUTHORIZED"
    assert anonymous.get("/api/tokens/tok_missing/mcp-config").status_code == 401
    assert anonymous.get("/api/session").status_code == 401
    bad = anonymous.get("/api/tokens", headers={"Authorization": "Bearer bogus"})
    assert bad.status_code == 401


def test_token_validation_and_conflict_errors(tmp_path: Path) -> None:
    app = _app(tmp_path)
    client = _client(app)
    created = _create(client, "甲", "read")
    conflict = client.post("/api/tokens", json={"name": "甲", "permission": "write"})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "CONFLICT"
    invalid = client.post("/api/tokens", json={"name": "本机", "permission": "owner"})
    assert invalid.status_code == 400
    body = invalid.json()["error"]
    assert body["code"] == "INVALID_ARGUMENT"
    codes = {(item["field"], item["code"]) for item in body["details"]["errors"]}
    assert ("name", "reserved") in codes
    assert ("permission", "enum") in codes
    unknown = client.post("/api/tokens", json={"name": "乙", "permission": "read", "foo": 1})
    assert unknown.status_code == 400
    assert unknown.json()["error"]["details"]["errors"][0]["field"] == "foo"

    patch_empty = client.patch(f"/api/tokens/{created['token_id']}", json={})
    assert patch_empty.status_code == 400
    assert patch_empty.json()["error"]["code"] == "INVALID_ARGUMENT"
    patch_missing = client.patch("/api/tokens/tok_missing", json={"enabled": False})
    assert patch_missing.status_code == 404
    reset_missing = client.post("/api/tokens/tok_missing/reset")
    assert reset_missing.status_code == 404


def test_body_limits_and_malformed_json(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    (home / "config" / "cubby.json").write_text(json.dumps({"storage": {"max_json_body_kb": 1}}), encoding="utf-8")
    app = create_app(home)
    client = _client(app)
    too_large = client.post("/api/tokens", content=b'{"name":"' + b"a" * 2048 + b'","permission":"read"}')
    assert too_large.status_code == 413
    assert too_large.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert too_large.json()["error"]["details"]["max_bytes"] == 1024

    malformed = client.post("/api/tokens", content=b"{bad")
    assert malformed.status_code == 400
    assert malformed.json()["error"]["code"] == "INVALID_ARGUMENT"
    empty = client.post("/api/tokens", content=b"")
    assert empty.status_code == 400
    not_object = client.post("/api/tokens", content=b"[]")
    assert not_object.status_code == 400
    assert "JSON 对象" in not_object.json()["error"]["details"]["errors"][0]["message"]
    non_utf8 = client.post("/api/tokens", content=b"\xff\xfe")
    assert non_utf8.status_code == 400


def test_unknown_route_and_method_use_error_object(tmp_path: Path) -> None:
    app = _app(tmp_path)
    client = _client(app)
    missing = client.get("/api/not-found")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"
    wrong_method = client.get("/api/login")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "INVALID_ARGUMENT"
    assert wrong_method.json()["error"]["details"] == {}


def test_lan_bearer_and_cookie_permission_matrix(tmp_path: Path) -> None:
    app = _app(tmp_path)
    host = _client(app)
    read_token = _create(host, "只读同事", "read")
    write_token = _create(host, "读写同事", "write")
    lan = _client(app, "192.168.1.30")

    no_auth = lan.get("/api/tokens")
    assert no_auth.status_code == 401
    assert no_auth.json()["error"]["code"] == "UNAUTHORIZED"
    for token in (read_token, write_token):
        headers = {"Authorization": f"Bearer {token['secret']}"}
        for method, path, payload in (
            ("GET", "/api/tokens", None),
            ("POST", "/api/tokens", {"name": "x", "permission": "read"}),
            ("PATCH", f"/api/tokens/{read_token['token_id']}", {"enabled": False}),
            ("DELETE", f"/api/tokens/{read_token['token_id']}", None),
            ("POST", f"/api/tokens/{read_token['token_id']}/reset", None),
            ("GET", f"/api/tokens/{read_token['token_id']}/mcp-config", None),
        ):
            response = lan.request(method, path, headers=headers, json=payload)
            assert response.status_code == 403, (method, path, response.text)
            assert response.json()["error"]["code"] == "FORBIDDEN"
            assert response.json()["error"]["details"]["reason"] == "host_only"
        bad = lan.get("/api/tokens", headers={"Authorization": "Bearer cb_" + "x" * 43})
        assert bad.status_code == 401
        malformed = lan.get("/api/tokens", headers={"Authorization": "Basic abc"})
        assert malformed.status_code == 401

    # 登录换取 Cookie
    login = lan.post("/api/login", json={"token": write_token["secret"]})
    assert login.status_code == 200
    assert login.json() == {"ok": True, "name": "读写同事", "permission": "write", "is_host": False}
    assert write_token["secret"] not in login.text
    set_cookie = login.headers["set-cookie"].lower()
    assert "cubby_session=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie
    assert "path=/" in set_cookie
    assert "max-age=604800" in set_cookie
    # Cookie 已认证但不是主人：403 而非 401
    with_cookie = lan.get("/api/tokens")
    assert with_cookie.status_code == 403
    assert with_cookie.json()["error"]["details"]["reason"] == "host_only"

    # 停用令牌后同一 Cookie 立即失效（401）
    host.patch(f"/api/tokens/{write_token['token_id']}", json={"enabled": False})
    disabled = lan.get("/api/tokens")
    assert disabled.status_code == 401
    assert disabled.json()["error"]["code"] == "UNAUTHORIZED"
    # 登录已停用令牌同样失败
    relogin = lan.post("/api/login", json={"token": write_token["secret"]})
    assert relogin.status_code == 401

    # 另一个令牌登录后删除，同样立即失效
    other = _create(host, "临时", "read")
    lan2 = _client(app, "192.168.1.31")
    ok_login = lan2.post("/api/login", json={"token": other["secret"]})
    assert ok_login.status_code == 200
    assert lan2.get("/api/tokens").status_code == 403
    host.delete(f"/api/tokens/{other['token_id']}")
    assert lan2.get("/api/tokens").status_code == 401


def test_login_logout_and_errors(tmp_path: Path) -> None:
    app = _app(tmp_path)
    host = _client(app)
    token = _create(host, "同事", "read")
    lan = _client(app, "192.168.1.40")
    for payload in ({}, {"token": ""}, {"token": "   "}, {"token": 123}):
        response = lan.post("/api/login", json=payload)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "INVALID_ARGUMENT"
    wrong = lan.post("/api/login", json={"token": "cb_" + "a" * 43})
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "UNAUTHORIZED"
    assert "cb_" + "a" * 43 not in wrong.text
    good = lan.post("/api/login", json={"token": f"  {token['secret']}  "})
    assert good.status_code == 200
    assert lan.get("/api/tokens").status_code == 403
    logout = lan.post("/api/logout")
    assert logout.status_code == 200
    assert logout.json() == {"ok": True}
    clear_cookie = logout.headers["set-cookie"].lower()
    assert "cubby_session=" in clear_cookie
    assert "max-age=0" in clear_cookie
    assert lan.get("/api/tokens").status_code == 401


def test_login_rate_limiting_with_retry_after(tmp_path: Path) -> None:
    clock = _MutableClock(1000.0)
    app = _app(tmp_path, clock=clock)
    host = _client(app)
    token = _create(host, "同事", "read")
    lan = _client(app, "192.168.1.50")
    wrong = {"token": "cb_" + "b" * 43}
    for index in range(5):
        clock.value = 1000.0 + index
        response = lan.post("/api/login", json=wrong)
        assert response.status_code == 401
    clock.value = 1005.0
    blocked = lan.post("/api/login", json={"token": token["secret"]})
    assert blocked.status_code == 429
    error = blocked.json()["error"]
    assert error["code"] == "RATE_LIMITED"
    assert error["details"]["retry_after"] == 55
    assert blocked.headers["retry-after"] == "55"
    # 同一 IP 被限流期间正确令牌也拒绝；其他 IP 不受影响
    other_ip = _client(app, "192.168.1.51")
    ok_other = other_ip.post("/api/login", json={"token": token["secret"]})
    assert ok_other.status_code == 200
    # 窗口滑过后恢复，成功登录清零
    clock.value = 1060.0
    recovered = lan.post("/api/login", json={"token": token["secret"]})
    assert recovered.status_code == 200
    for index in range(4):
        clock.value = 1061.0 + index
        assert lan.post("/api/login", json=wrong).status_code == 401
    clock.value = 1065.0
    assert lan.post("/api/login", json={"token": token["secret"]}).status_code == 200


def test_rate_limit_success_resets_counter(tmp_path: Path) -> None:
    clock = _MutableClock(2000.0)
    app = _app(tmp_path, clock=clock)
    host = _client(app)
    token = _create(host, "同事", "read")
    lan = _client(app, "192.168.1.60")
    wrong = {"token": "cb_" + "c" * 43}
    for index in range(4):
        clock.value = 2000.0 + index
        assert lan.post("/api/login", json=wrong).status_code == 401
    clock.value = 2004.0
    assert lan.post("/api/login", json={"token": token["secret"]}).status_code == 200
    for index in range(4):
        clock.value = 2005.0 + index
        assert lan.post("/api/login", json=wrong).status_code == 401
    clock.value = 2009.0
    assert lan.post("/api/login", json={"token": token["secret"]}).status_code == 200


def test_login_invalid_request_and_internal_error_release_rate_limit_slot(tmp_path: Path, monkeypatch: Any) -> None:
    clock = _MutableClock(3000.0)
    app = _app(tmp_path, clock=clock)
    host = _client(app)
    token = _create(host, "同事", "read")
    lan = _client(app, "192.168.1.61")
    wrong = {"token": "cb_" + "d" * 43}
    # 非法请求不占用失败名额：连续多次 400 后仍可正常登录
    for _ in range(6):
        assert lan.post("/api/login", json={"token": ""}).status_code == 400
    # 4 次失败 + 1 次内部异常（占位释放）后，第 5 次失败仍被允许，之后才限流
    for index in range(4):
        clock.value = 3001.0 + index
        assert lan.post("/api/login", json=wrong).status_code == 401
    original_authenticate = app.state.cubby.context.token_service.authenticate_secret
    calls = {"count": 0}

    def flaky_authenticate(secret: str) -> Any:
        calls["count"] += 1
        if calls["count"] == 1:
            raise CubbyError("STORAGE_ERROR", "模拟数据库异常")
        return original_authenticate(secret)

    monkeypatch.setattr(app.state.cubby.context.token_service, "authenticate_secret", flaky_authenticate)
    clock.value = 3005.0
    boom = lan.post("/api/login", json={"token": token["secret"]})
    assert boom.status_code == 500
    assert boom.json()["error"]["code"] == "STORAGE_ERROR"
    clock.value = 3006.0
    assert lan.post("/api/login", json=wrong).status_code == 401
    clock.value = 3007.0
    blocked = lan.post("/api/login", json={"token": token["secret"]})
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    # 窗口滑过后成功登录清零并撤销占位，立即恢复可用
    clock.value = 3067.0
    assert lan.post("/api/login", json={"token": token["secret"]}).status_code == 200
    clock.value = 3067.5
    assert lan.post("/api/login", json={"token": token["secret"]}).status_code == 200


def test_tampered_cookie_rejected(tmp_path: Path) -> None:
    app = _app(tmp_path)
    host = _client(app)
    token = _create(host, "同事", "write")
    lan = _client(app, "192.168.1.70")
    assert lan.post("/api/login", json={"token": token["secret"]}).status_code == 200
    original = lan.cookies.get("cubby_session")
    assert original is not None and "." in original
    segment, signature = original.split(".", 1)
    lan.cookies.clear()
    lan.cookies.set("cubby_session", f"{segment}.{signature[:-1]}{'A' if signature[-1] != 'A' else 'B'}")
    tampered = lan.get("/api/tokens")
    assert tampered.status_code == 401
    assert tampered.json()["error"]["code"] == "UNAUTHORIZED"


def test_internal_error_hides_details(tmp_path: Path) -> None:
    from starlette.routing import Route

    async def boom(_request: Any) -> Any:
        raise RuntimeError("internal detail /secret/path")

    app = _app(tmp_path)
    app.router.routes.append(Route("/boom", boom))
    client = TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False)
    response = client.get("/boom")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "internal detail" not in response.text
    assert "/secret/path" not in response.text
    assert "Traceback" not in response.text


def test_context_reuse_and_config_override(tmp_path: Path) -> None:
    home = tmp_path / "home"
    config = load_config(home, env={})
    context = build_context(home, config)
    app = create_app(context=context)
    client = _client(app)
    assert client.get("/api/config").status_code == 200
    assert (home / "config" / "session-secret.txt").is_file()
