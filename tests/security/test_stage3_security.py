from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tests.helpers import (
    DEFAULT_DESCRIPTION,
    auth_headers,
    create_image,
    create_token,
    harness,
    image_bytes,
    image_create_payload,
    make_home,
    sha256_hex,
    tool_err,
    tool_ok,
)


def _lan(main: Any) -> Any:
    return main.__class__(main.app, base_url="http://127.0.0.1", client=("192.168.1.20", 50000))


def _mcp_ping(client: Any, headers: dict[str, str] | None = None) -> Any:
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers=headers or {},
    )


def test_lan_mcp_requires_bearer_not_cookie(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, _files):
        reader = create_token(main, "reader", "read")
        lan = _lan(main)
        cookie_client = _lan(main)
        try:
            unauth = _mcp_ping(lan)
            assert unauth.status_code == 401
            assert unauth.json()["error"]["code"] == "UNAUTHORIZED"
            assert str(home) not in unauth.text
            login = cookie_client.post("/api/login", json={"token": reader["secret"]})
            assert login.status_code == 200
            cookie_ping = cookie_client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
            assert cookie_ping.status_code == 401
            assert cookie_ping.json()["error"]["code"] == "UNAUTHORIZED"
            ok = _mcp_ping(lan, headers=auth_headers(reader))
            assert ok.status_code == 200 and ok.json()["result"] == {}
            assert lan.get("/api/health").status_code == 401
        finally:
            lan.close()
            cookie_client.close()


def test_read_token_mcp_permission_matrix(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        asset = create_image(main, files)["asset"]
        reader = create_token(main, "reader", "read")
        lan = _lan(main)
        headers = auth_headers(reader)
        try:
            assert tool_ok(lan, "library_health", headers=headers)["overall"]["total_assets"] == 1
            assert tool_ok(lan, "get_contract", {"section": "vocabulary"}, headers=headers)["section"] == "vocabulary"
            assert tool_ok(lan, "search_assets", {"query": "测试"}, headers=headers)["total"] == 1
            assert (
                tool_ok(lan, "get_asset", {"asset_id": asset["asset_id"]}, headers=headers)["asset_id"]
                == asset["asset_id"]
            )
            assert (
                tool_ok(lan, "find_duplicate", {"file_hash": asset["file_hash"]}, headers=headers)["duplicate"] is True
            )
            download = tool_ok(lan, "get_download_url", {"asset_id": asset["asset_id"]}, headers=headers)
            path = urlsplit(download["download_url"]).path
            fetched = files.get(path)
            assert fetched.status_code == 200 and len(fetched.content) > 0

            upload_error = tool_err(
                lan,
                "get_upload_url",
                {"purpose": "asset", "mime": "image/png", "size_bytes": 10},
                headers=headers,
            )
            assert upload_error["code"] == "FORBIDDEN" and upload_error["details"]["reason"] == "read_only"
            create_error = tool_err(
                lan,
                "create_asset",
                image_create_payload("images/2026/12/aaaaaaaaaaaa.png"),
                headers=headers,
            )
            assert create_error["code"] == "FORBIDDEN" and create_error["details"]["reason"] == "read_only"
            for name in ("archive_asset", "restore_asset"):
                error = tool_err(lan, name, {"asset_id": asset["asset_id"]}, headers=headers)
                assert error["code"] == "FORBIDDEN" and error["details"]["reason"] == "read_only"
            update_error = tool_err(
                lan, "update_asset", {"asset_id": asset["asset_id"], "caption": "越权"}, headers=headers
            )
            assert update_error["code"] == "FORBIDDEN" and update_error["details"]["reason"] == "read_only"
            delete_error = tool_err(
                lan,
                "delete_asset",
                {"asset_id": asset["asset_id"], "confirm_asset_id": asset["asset_id"]},
                headers=headers,
            )
            assert delete_error["code"] == "FORBIDDEN" and delete_error["details"]["reason"] == "host_only"
            vocabulary_error = tool_err(
                lan,
                "update_vocabulary",
                {"version": 1, "groups": [], "aliases": {}, "forbidden": []},
                headers=headers,
            )
            assert vocabulary_error["code"] == "FORBIDDEN"
            assert vocabulary_error["details"]["reason"] == "host_only"
        finally:
            lan.close()


def test_write_token_owner_isolation_and_host_override(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        writer = create_token(main, "writer", "write")
        other = create_token(main, "other", "write")
        lan = _lan(main)
        headers = auth_headers(writer)
        other_headers = auth_headers(other)
        try:
            content = image_bytes()
            issued = tool_ok(
                lan,
                "get_upload_url",
                {"purpose": "asset", "mime": "image/png", "size_bytes": len(content)},
                headers=headers,
            )
            put = files.put(urlsplit(issued["upload_url"]).path, content=content, headers={"Content-Type": "image/png"})
            assert put.status_code == 200
            payload = image_create_payload(str(issued["object_key"]), file_hash=sha256_hex(content))
            created = tool_ok(lan, "create_asset", payload, headers=headers)
            asset = created["asset"]
            assert asset["owner"] == "writer"
            asset_id = asset["asset_id"]
            updated = tool_ok(
                lan,
                "update_asset",
                {"asset_id": asset_id, "description": DEFAULT_DESCRIPTION + "补充"},
                headers=headers,
            )
            assert updated["revision"] == 2
            for name, args in (
                ("update_asset", {"asset_id": asset_id, "caption": "别人改"}),
                ("archive_asset", {"asset_id": asset_id}),
                ("restore_asset", {"asset_id": asset_id}),
            ):
                error = tool_err(lan, name, args, headers=other_headers)
                assert error["code"] == "FORBIDDEN" and error["details"]["reason"] == "not_owner"
            delete_other = tool_err(
                lan,
                "delete_asset",
                {"asset_id": asset_id, "confirm_asset_id": asset_id},
                headers=other_headers,
            )
            assert delete_other["code"] == "FORBIDDEN" and delete_other["details"]["reason"] == "host_only"
            host_updated = tool_ok(main, "update_asset", {"asset_id": asset_id, "caption": "主机修订"})
            assert host_updated["caption"] == "主机修订" and host_updated["owner"] == "writer"
            tool_ok(main, "archive_asset", {"asset_id": asset_id})
            writer_delete = tool_err(
                lan,
                "delete_asset",
                {"asset_id": asset_id, "confirm_asset_id": asset_id},
                headers=headers,
            )
            assert writer_delete["code"] == "FORBIDDEN" and writer_delete["details"]["reason"] == "host_only"
            writer_vocabulary = tool_err(
                lan,
                "update_vocabulary",
                {"version": 1, "groups": [], "aliases": {}, "forbidden": []},
                headers=headers,
            )
            assert writer_vocabulary["code"] == "FORBIDDEN"
            assert writer_vocabulary["details"]["reason"] == "host_only"
            purged = tool_ok(main, "delete_asset", {"asset_id": asset_id, "confirm_asset_id": asset_id})
            assert purged["ok"] is True
        finally:
            lan.close()


def test_disabled_token_immediate_and_secret_non_disclosure(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        asset = create_image(main, files)["asset"]
        token = create_token(main, "shortlived", "write")
        lan = _lan(main)
        headers = auth_headers(token)
        try:
            assert tool_ok(lan, "library_health", headers=headers)["overall"]["total_assets"] == 1
            patched = main.patch(f"/api/tokens/{token['token_id']}", json={"enabled": False})
            assert patched.status_code == 200
            denied = _mcp_ping(lan, headers=headers)
            assert denied.status_code == 401
            assert tool_err(main, "get_asset", {"asset_id": "as_000000000000"})["code"] == "NOT_FOUND"
            responses = [
                main.get("/api/health").text,
                main.get("/api/audit").text,
                main.get("/api/vocabulary").text,
                main.get("/api/assets").text,
                main.get(f"/api/assets/{asset['asset_id']}").text,
            ]
            secret_file = (home / "config" / "session-secret.txt").read_text(encoding="utf-8").strip()
            for body in responses:
                assert token["secret"] not in body
                assert secret_file not in body
                assert "Traceback" not in body
                assert str(home) not in body
            error_body = main.get("/api/assets/as_000000000000").text
            assert str(home) not in error_body and "Traceback" not in error_body
            traversal = main.get("/api/assets/..%2F..%2Fconfig%2Fsession-secret.txt/media")
            assert traversal.status_code == 404
        finally:
            lan.close()
        assert ctx.session_key
