from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from cubby_library.interfaces.rest.app import create_app
from cubby_library.storage.audit import list_audit
from cubby_library.storage.db import connect


class _Clock:
    def __init__(self, value: float = 10_000.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


def test_owner_init_tokens_login_and_disable_immediate(tmp_path: Path) -> None:
    """P0 旅程 1 前半：本机主人令牌 → 创建只读/读写令牌 → 局域网 Cookie 登录 → 权限生效与停用立即失效。"""
    clock = _Clock()
    app = create_app(tmp_path / "home", clock=clock)
    context = app.state.cubby.context
    host_secret = context.token_service.ensure_host_token().secret
    host = TestClient(
        app,
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 50000),
        headers={"Authorization": f"Bearer {host_secret}"},
    )
    anonymous_local = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
    lan = TestClient(app, base_url="http://127.0.0.1", client=("192.168.1.88", 50000))

    # 1. 启动即生成内置「本机」主人令牌；回环不再免凭证，携带主人令牌才为主人
    assert anonymous_local.get("/api/config").json()["is_host"] is False
    assert anonymous_local.get("/api/tokens").status_code == 401
    assert host.get("/api/config").json()["is_host"] is True
    assert host.get("/api/tokens").status_code == 200

    # 2. 创建只读与读写令牌
    read_token = host.post("/api/tokens", json={"name": "只读同事", "permission": "read"}).json()
    write_token = host.post("/api/tokens", json={"name": "读写同事", "permission": "write"}).json()
    assert read_token["permission"] == "read" and write_token["permission"] == "write"
    assert host.get("/api/tokens").json()["total"] == 3

    # 3. 局域网未登录 401；Bearer 可用但不是主人；登录换 Cookie
    assert lan.get("/api/tokens").status_code == 401
    with_bearer = lan.get("/api/tokens", headers={"Authorization": f"Bearer {write_token['secret']}"})
    assert with_bearer.status_code == 403
    assert with_bearer.json()["error"]["details"]["reason"] == "host_only"
    login = lan.post("/api/login", json={"token": read_token["secret"]})
    assert login.status_code == 200
    assert login.json()["name"] == "只读同事"
    assert "httponly" in login.headers["set-cookie"].lower()
    assert lan.get("/api/tokens").status_code == 403

    # 4. 停用令牌后同一 Cookie 立即失效
    host.patch(f"/api/tokens/{read_token['token_id']}", json={"enabled": False})
    after_disable = lan.get("/api/tokens")
    assert after_disable.status_code == 401
    assert after_disable.json()["error"]["code"] == "UNAUTHORIZED"
    # 重新启用后恢复，再删除则再次立即失效
    host.patch(f"/api/tokens/{read_token['token_id']}", json={"enabled": True})
    assert lan.get("/api/tokens").status_code == 403
    host.delete(f"/api/tokens/{read_token['token_id']}")
    assert lan.get("/api/tokens").status_code == 401

    # 读写令牌登录与退出
    lan2 = TestClient(app, base_url="http://127.0.0.1", client=("192.168.1.89", 50000))
    ok_login = lan2.post("/api/login", json={"token": write_token["secret"]})
    assert ok_login.status_code == 200
    assert ok_login.json()["permission"] == "write"
    assert lan2.get("/api/tokens").status_code == 403
    assert lan2.post("/api/logout").status_code == 200
    assert lan2.get("/api/tokens").status_code == 401

    # 审计记录操作者且不含令牌明文
    conn = connect(tmp_path / "home" / "data" / "library.db")
    try:
        entries = list_audit(conn, limit=100)
    finally:
        conn.close()
    actions = {entry.action for entry in entries}
    assert {"token.create", "token.update", "token.delete"} <= actions
    assert all(entry.actor == "本机" for entry in entries)
    for entry in entries:
        detail_text = repr(entry.detail)
        assert write_token["secret"] not in detail_text
        assert read_token["secret"] not in detail_text
