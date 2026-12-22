"""阶段 5 集成测试：单文件 Web UI、CSP、会话身份、权限可见性与审计时间过滤。"""

from __future__ import annotations

import re
from pathlib import Path

from starlette.testclient import TestClient

from cubby_library.interfaces.context import build_context
from cubby_library.interfaces.rest.app import create_app
from tests.helpers import auth_headers, create_image, create_token, harness, make_home, tool_ok


def test_index_html_csp_nonce_and_no_external_assets(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, host_client, _files):
        first = host_client.get("/")
        assert first.status_code == 200
        assert first.headers["content-type"].startswith("text/html")
        csp = first.headers.get("content-security-policy", "")
        assert "default-src 'self'" in csp
        assert "script-src 'nonce-" in csp
        assert "object-src 'none'" in csp and "frame-ancestors 'none'" in csp
        assert "unsafe-inline" not in csp
        assert first.headers.get("x-content-type-options") == "nosniff"
        nonce_match = re.search(r"script-src 'nonce-([A-Za-z0-9_-]+)'", csp)
        assert nonce_match is not None
        nonce = nonce_match.group(1)
        html = first.text
        assert nonce in html
        assert html.count('nonce="' + nonce + '"') == 2
        assert "__CSP_NONCE__" not in html
        second = host_client.get("/")
        second_nonce = re.search(r"script-src 'nonce-([A-Za-z0-9_-]+)'", second.headers["content-security-policy"])
        assert second_nonce is not None and second_nonce.group(1) != nonce
        for content in (html, second.text):
            assert not re.search(r"https?://", content)
            assert not re.search(r"<script[^>]+\bsrc\s*=", content, re.IGNORECASE)
            assert not re.search(r"\bstyle\s*=", content, re.IGNORECASE)
            assert "innerHTML" not in content
        required_texts = [
            "登录",
            "输入访问令牌登录。",
            "退出登录",
            "素材库",
            "健康度",
            "词表管理",
            "操作记录",
            "使用概览",
            "令牌管理",
            "网格视图",
            "列表视图",
            "复制 MCP 配置",
            "复制令牌",
            "新建令牌",
            "筛选",
            "建议处理",
            "运行状态",
            "彻底删除",
            "暂未生成轻量播放版",
            "get_contract",
            "本机模式",
            "局域网模式",
            "以图搜图",
            "弱相关参考",
            "语义搜索",
            "常用标签",
            "分组与标签",
            "别名映射",
            "禁用词",
            "当前模式",
            "可切换的模式",
            "切换到此模式",
            "局域网内访问地址",
            "切换过程中页面会短暂重连；桌面窗口和已保存的令牌不受影响。",
        ]
        for text in required_texts:
            assert text in html, text
        # 新交互骨架：轻量筛选 + 标签弹窗、模式切换入口、一次性令牌明文弹窗、词表多标签页
        for element_id in (
            "mode-switch",
            "who",
            "search-form",
            "search-mode",
            "image-query-input",
            "image-query-btn",
            "image-query-preview",
            "media-type-tabs",
            "category-tabs",
            "status-filter",
            "tag-suggest",
            "active-filters",
            "modal-root",
            "token-create-open",
            "token-list",
            "vocab-content",
            "audit-range",
            "usage-period",
        ):
            assert f'id="{element_id}"' in html, element_id
        for removed in (
            'id="search-submit"',
            'id="filter-reset"',
            "同事访问地址",
            "切换到本机模式后，局域网地址会立即无法访问",
            "桌面应用会自动登录本机",
            "技术详情（排查用）",
            "health-reindex",
            "runReindex",
            'name: "run-mode"',
            'id="filter-tags"',
            'id="filter-exclude-tags"',
            'id="toggle-more-filters"',
            'id="filter-tags-picker"',
            'id="filter-exclude-picker"',
            'id="category-field"',
            'id="filter-owner"',
            'id="filter-batch"',
            'id="status-tabs"',
            '<details class="token-more"',
            "secret-row",
            "secret-code",
            "token-name-input",
        ):
            assert removed not in html, removed
        # 素材库信息层级：硬筛选在上、语义搜索在下；搜索/重置按钮移除，清空入口保留排序并更新空状态文案
        page_start = html.index('id="page-library"')
        page_end = html.index('id="page-detail"')
        library_html = html[page_start:page_end]
        order_ids = (
            "media-type-tabs",
            "category-tabs",
            "status-filter",
            "filter-sort",
            "tag-suggest",
            "search-form",
            "filter-q",
            "image-query-input",
            "image-query-btn",
            "image-query-preview",
            "search-mode",
            "active-filters",
        )
        positions = [library_html.index(f'id="{element_id}"') for element_id in order_ids]
        assert positions == sorted(positions)
        assert "点击「清除全部」" in html and "点击「重置」" not in html
        assert "state.filters.sort = sort;" in html
        # 「清除全部」必须同时退出传图搜图状态，且保留当前排序
        assert re.search(
            r"function resetFilters\(\) \{\s*const sort = state\.filters\.sort;\s*"
            r"clearImageQuery\(true\);",
            html,
        )
        assert 'setHidden(byId("who"), Boolean(session.is_host))' in html
        assert 'byId("identity").textContent = session.is_host ? ""' in html
        # 运行模式入口仅本机身份显示；局域网其他令牌登录后不显示本机/局域网模式
        assert "setHidden(button, !host)" in html
        assert "if (!host) { clearNode(button); return; }" in html
        assert ".mode-switch.static" not in html
        assert '"当前运行模式"' not in html
        assert 'if (currentMode === "lan")' in html
        assert 'text: "当前模式"' in html and 'text: "可切换的模式"' in html
        assert "/mcp-config" in html and "复制 MCP 配置" in html
        assert 'window.location.origin + "/mcp"' not in html
        assert "令牌明文默认隐藏" not in html
        assert "当前是本机地址，发给同事请改用局域网 IP 打开本页再复制" not in html
        assert "令牌用于让同事或 AI 助手访问素材库；列表不显示明文，创建或重置时展示一次，也可随时复制 MCP 配置" in html
        assert "列表不显示令牌明文；创建或重置时会展示一次，也可随时点击「复制 MCP 配置」获取包含令牌的配置。" in html
        assert (
            "当前为本机模式，只有这台电脑可以访问，无需创建令牌；需要给局域网里的同事使用时，请先切换到局域网模式。"
            in html
        )
        assert "切换到局域网模式后可创建令牌" in html
        assert "切换到局域网模式后可复制 MCP 配置" in html
        assert "切换到局域网模式后可复制普通令牌的 MCP 配置" in html
        assert "配置中包含令牌" in html
        # 详情/列表异步请求带序号防旧响应覆盖；字段错误定位不拼接 CSS 选择器
        assert "state.librarySeq" in html and "state.detailSeq" in html
        assert "node.dataset.errorFor === String(item.field)" in html
        assert "[data-error-for='\" + String(item.field)" not in html
        # 品牌 logo：页面内两处品牌标引用抠出透明底的 /logo.png，favicon 走同源静态路由
        assert html.count('<img src="/logo.png" alt="">') == 2
        assert 'viewBox="0 0 168 168"' not in html
        assert "mark-accent" not in html
        assert '<link rel="icon" type="image/png" sizes="256x256" href="/favicon.png?v=2">' in html
        assert '<link rel="icon" href="/favicon.ico?v=2" sizes="any">' in html


def test_brand_icon_routes_are_public_and_served(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    context = build_context(home)
    app = create_app(context=context)
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50001))
    try:
        for path, expected_size in (("/logo.png", 512), ("/favicon.png", 256)):
            res = client.get(path)
            assert res.status_code == 200
            assert res.headers["content-type"].startswith("image/png")
            assert res.headers["cache-control"] == "public, max-age=86400"
            assert res.headers["x-content-type-options"] == "nosniff"
            assert res.content.startswith(b"\x89PNG\r\n\x1a\n")
            width = int.from_bytes(res.content[16:20], "big")
            height = int.from_bytes(res.content[20:24], "big")
            assert (width, height) == (expected_size, expected_size)
            assert res.content[25] == 6  # RGBA：透明底抠图
        ico = client.get("/favicon.ico")
        assert ico.status_code == 200
        assert ico.headers["content-type"].startswith("image/x-icon")
        assert ico.content.startswith(b"\x00\x00\x01\x00")
    finally:
        client.close()
        context.close()


def test_session_endpoint_host_lan_login_and_logout(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    context = build_context(home)
    app = create_app(context=context)
    host_secret = context.token_service.ensure_host_token().secret
    host_client = TestClient(
        app,
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 50000),
        headers={"Authorization": f"Bearer {host_secret}"},
    )
    lan_client = TestClient(app, base_url="http://127.0.0.1", client=("192.168.1.50", 51000))
    try:
        host_session = host_client.get("/api/session")
        assert host_session.status_code == 200
        host_payload = host_session.json()
        assert host_payload["is_host"] is True and host_payload["permission"] == "write"

        anonymous = lan_client.get("/api/session")
        assert anonymous.status_code == 401
        assert anonymous.json()["error"]["code"] == "UNAUTHORIZED"
        config = lan_client.get("/api/config")
        assert config.status_code == 200 and config.json()["is_host"] is False
        assert "token" not in config.json() and "path" not in config.json()

        read_token = create_token(host_client, "只读浏览器", "read")
        write_token = create_token(host_client, "读写浏览器", "write")
        wrong = lan_client.post("/api/login", json={"token": "cb_invalid"})
        assert wrong.status_code == 401
        logged = lan_client.post("/api/login", json={"token": read_token["secret"]})
        assert logged.status_code == 200
        assert logged.json()["name"] == "只读浏览器"
        session = lan_client.get("/api/session")
        assert session.status_code == 200
        assert session.json() == {
            "is_host": False,
            "name": "只读浏览器",
            "actor": "只读浏览器",
            "permission": "read",
        }
        logged_out = lan_client.post("/api/logout")
        assert logged_out.status_code == 200
        assert lan_client.get("/api/session").status_code == 401

        bearer_session = lan_client.get("/api/session", headers=auth_headers(write_token))
        assert bearer_session.status_code == 200
        assert bearer_session.json()["permission"] == "write"
    finally:
        host_client.close()
        lan_client.close()
        context.close()


def test_ui_permission_matrix_for_read_and_write_tokens(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, host_client, files):
        owner_read = create_token(host_client, "只读甲", "read")
        owner_write = create_token(host_client, "读写乙", "write")
        asset = create_image(host_client, files, caption="权限测试素材", tags=["测试", "权限", "素材"])["asset"]
        asset_id = asset["asset_id"]
        lan_client = TestClient(create_app(context=ctx), base_url="http://127.0.0.1", client=("192.168.1.50", 51000))
        try:
            for path in ("/api/tokens", "/api/audit", "/api/usage"):
                assert host_client.get(path).status_code == 200
                assert lan_client.get(path, headers=auth_headers(owner_write)).status_code == 403
            assert host_client.get("/api/vocabulary").status_code == 200
            assert lan_client.get("/api/vocabulary", headers=auth_headers(owner_write)).status_code == 200
            denied_put = lan_client.put(
                "/api/vocabulary",
                json={"version": 1, "groups": [], "aliases": {}, "forbidden": []},
                headers=auth_headers(owner_write),
            )
            assert denied_put.status_code == 403
            read_get = lan_client.get("/api/assets/" + asset_id, headers=auth_headers(owner_read))
            assert read_get.status_code == 200
            read_patch = lan_client.patch(
                "/api/assets/" + asset_id,
                json={"caption": "只读不能改", "if_revision": asset["revision"]},
                headers=auth_headers(owner_read),
            )
            assert read_patch.status_code == 403
            assert read_patch.json()["error"]["code"] == "FORBIDDEN"
            other = lan_client.patch(
                "/api/assets/" + asset_id,
                json={"caption": "非归属不能改", "if_revision": asset["revision"]},
                headers=auth_headers(owner_write),
            )
            assert other.status_code == 403
            assert other.json()["error"]["code"] == "FORBIDDEN"
            updated = tool_ok(
                host_client,
                "update_asset",
                {"asset_id": asset_id, "caption": "主人修改成功", "if_revision": asset["revision"]},
            )
            assert updated["caption"] == "主人修改成功"
        finally:
            lan_client.close()


def test_audit_time_filter_rest_and_service(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, host_client, files):
        created = create_image(host_client, files, caption="审计时间筛选素材")
        assert created["asset"]["asset_id"]
        all_entries = host_client.get("/api/audit", params={"limit": 50})
        assert all_entries.status_code == 200
        data = all_entries.json()
        assert data["total"] >= 1 and data["items"]
        action_filtered = host_client.get("/api/audit", params={"action": "asset.create"})
        assert action_filtered.status_code == 200
        assert all(item["action"] == "asset.create" for item in action_filtered.json()["items"])
        future = host_client.get("/api/audit", params={"since": "2999-01-01T00:00:00Z"})
        assert future.status_code == 200 and future.json()["total"] == 0
        past = host_client.get("/api/audit", params={"until": "2000-01-01T00:00:00Z"})
        assert past.status_code == 200 and past.json()["total"] == 0
        early = host_client.get("/api/audit", params={"since": "2000-01-01T00:00:00Z", "until": "2999-01-01T00:00:00Z"})
        assert early.status_code == 200 and early.json()["total"] >= data["total"]
