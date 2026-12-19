from __future__ import annotations

from pathlib import Path

from cubby_library.storage.audit import list_audit
from cubby_library.storage.db import connect
from cubby_library.validation import normalize_text
from tests.helpers import (
    DEFAULT_DESCRIPTION,
    auth_headers,
    create_audio,
    create_image,
    create_token,
    create_video,
    harness,
    make_home,
    tool_err,
    tool_ok,
)


def test_health_tags_and_vocabulary(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        health = main.get("/api/health")
        assert health.status_code == 200
        data = health.json()
        assert data["overall"]["total_assets"] == 0 and data["overall"]["storage_bytes"] == 0
        assert data["retrieval"]["vector_mode"] == "on"
        assert data["retrieval"]["text_model"]["available"] is False
        assert "模型文件缺失" in data["retrieval"]["text_model"]["reason"]
        assert "cubby models pull text" in data["retrieval"]["text_model"]["hint"]
        assert "cubby models pull image" in data["retrieval"]["image_model"]["hint"]
        assert data["retrieval"]["pending_vectors"] == {"text": 0, "image": 0}
        assert data["integrity"]["database"] == "ok"
        assert data["integrity"]["vocabulary_configured"] is False
        hint = data["integrity"]["vocabulary_hint"]
        assert "可选" in hint and "词表" in hint
        assert "MCP" not in hint and "PUT" not in hint and "令牌" not in hint
        assert data["tags"] == {"total_tags": 0, "top_tags": [], "untagged_assets": 0}

        create_image(main, files, tags=["猫", "室内"])
        create_video(main, files, tags=["猫", "海边"], data=b"\x00\x00\x00\x18ftypmp42" + b"\x0d" * 20)
        create_audio(main, files, "bgm", tags=["音乐"])
        health2 = main.get("/api/health").json()
        assert health2["overall"]["total_assets"] == 3
        assert health2["overall"]["by_media_type"] == {"image": 1, "video": 1, "audio": 1}
        assert health2["overall"]["by_category"]["clip"] == 1
        assert health2["overall"]["by_category"]["bgm"] == 1
        assert health2["overall"]["storage_bytes"] > 0
        assert health2["integrity"]["videos_missing_preview"] == 0
        assert health2["retrieval"]["coverage"]["text"] == {"ready": 0, "total": 3}
        assert health2["retrieval"]["coverage"]["image"] == {"ready": 0, "total": 2}
        assert health2["tags"]["total_tags"] == 4
        assert health2["tags"]["top_tags"][0] == {"tag": "猫", "count": 2}
        assert health2["tags"]["untagged_assets"] == 0

        default_vocab = main.get("/api/vocabulary")
        assert default_vocab.status_code == 200 and default_vocab.json()["version"] == 1
        payload = {
            "version": 1,
            "groups": [{"name": "主体", "tags": ["人物", "动物"]}, {"name": "场景", "tags": ["室内"]}],
            "aliases": {"白兔": "兔子"},
            "forbidden": ["敏感词"],
        }
        saved = main.put("/api/vocabulary", json=payload)
        assert saved.status_code == 200
        assert saved.json()["version"] == 2
        assert saved.json()["groups"][0]["name"] == "主体"
        second = main.put("/api/vocabulary", json=payload)
        assert second.status_code == 200 and second.json()["version"] == 3
        assert main.get("/api/vocabulary").json()["version"] == 3
        health3 = main.get("/api/health").json()
        assert health3["integrity"]["vocabulary_configured"] is True
        assert health3["integrity"]["vocabulary_hint"] == ""
        duplicate = {
            "version": 1,
            "groups": [{"name": "甲", "tags": ["猫"]}, {"name": "乙", "tags": ["猫"]}],
            "aliases": {},
            "forbidden": [],
        }
        bad = main.put("/api/vocabulary", json=duplicate)
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "INVALID_ARGUMENT"
        alias_loop = {"version": 1, "groups": [], "aliases": {"a": "b", "b": "c"}, "forbidden": []}
        assert main.put("/api/vocabulary", json=alias_loop).status_code == 400
        conn = connect(_ctx.db_path)
        try:
            audits = list_audit(conn, action="vocabulary.update")
            assert len(audits) == 2 and audits[0].detail["version"] == 3
        finally:
            conn.close()
        tags = main.get("/api/tags").json()
        assert tags["total"] == 4 and tags["items"][0]["count"] == 2


def test_mcp_update_vocabulary_and_errors(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, _files):
        initial = tool_ok(main, "get_contract", {"section": "vocabulary"})
        assert initial["version"] == 1
        payload = {
            "version": 1,
            "groups": [{"name": "主体", "tags": ["人物", "动物"]}, {"name": "场景", "tags": ["室内"]}],
            "aliases": {"白兔": "兔子"},
            "forbidden": ["敏感词"],
        }
        saved = tool_ok(main, "update_vocabulary", payload)
        assert saved["version"] == 2
        assert saved["groups"] == [{"name": "主体", "tags": ["人物", "动物"]}, {"name": "场景", "tags": ["室内"]}]
        assert saved["aliases"] == {"白兔": "兔子"} and saved["forbidden"] == ["敏感词"]
        assert tool_ok(main, "get_contract", {"section": "vocabulary"})["version"] == 2
        again = tool_ok(main, "update_vocabulary", payload)
        assert again["version"] == 3
        health = main.get("/api/health").json()
        assert health["integrity"]["vocabulary_configured"] is True

        duplicate = {**payload, "groups": [{"name": "甲", "tags": ["猫"]}, {"name": "乙", "tags": ["猫"]}]}
        error = tool_err(main, "update_vocabulary", duplicate)
        assert error["code"] == "INVALID_ARGUMENT"
        assert error["details"]["guide"] == "vocabulary"
        assert "vocabulary" in error["details"]["contract_hint"]
        assert any(
            item["field"] == "groups.tags" and item["code"] == "duplicate" for item in error["details"]["errors"]
        )

        missing = tool_err(main, "update_vocabulary", {"version": 1, "groups": []})
        assert missing["code"] == "INVALID_ARGUMENT"
        missing_fields = {item["field"] for item in missing["details"]["errors"]}
        assert {"aliases", "forbidden"} <= missing_fields
        assert missing["details"]["guide"] == "vocabulary"

        unknown = tool_err(main, "update_vocabulary", {**payload, "extra": 1})
        assert unknown["code"] == "INVALID_ARGUMENT"
        assert unknown["details"]["errors"][0]["field"] == "extra"

        assert main.get("/api/vocabulary").json()["version"] == 3
        conn = connect(ctx.db_path)
        try:
            audits = list_audit(conn, action="vocabulary.update")
            assert len(audits) == 2 and audits[0].detail["version"] == 3
        finally:
            conn.close()


def test_audit_usage_reindex_and_permissions(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        asset = create_image(main, files)["asset"]
        asset_id = asset["asset_id"]
        long_description = "长描述" * 40
        main.patch(f"/api/assets/{asset_id}", json={"description": long_description, "if_revision": 1})
        tool_ok(main, "archive_asset", {"asset_id": asset_id})
        create_video(main, files, data=b"\x00\x00\x00\x18ftypmp42" + b"\x0e" * 20)
        create_audio(main, files, "bgm")
        tool_ok(main, "search_assets", {"query": "测试"})
        audio_asset = tool_ok(main, "search_assets", {"media_type": "audio"})["items"][0]
        download = tool_ok(main, "get_download_url", {"asset_id": audio_asset["asset_id"]})
        assert download["variant"] == "original" and download["download_url"].startswith("http://")

        audit = main.get("/api/audit", params={"action": "asset.update"})
        assert audit.status_code == 200
        audit_body = audit.json()
        assert audit_body["total"] == 1
        entry = audit_body["items"][0]
        assert entry["action"] == "asset.update" and entry["asset_id"] == asset_id
        stored_description = normalize_text(DEFAULT_DESCRIPTION)
        expected_old = stored_description[:40] + f"…（共 {len(stored_description)} 字）"
        assert entry["detail"]["changes"]["description"]["old"] == expected_old
        filtered = main.get(
            "/api/audit", params={"asset_id": asset_id, "actor": "本机", "limit": 1, "offset": 0}
        ).json()
        assert filtered["total"] >= 3 and len(filtered["items"]) == 1
        assert main.get("/api/audit", params={"limit": 0}).status_code == 400
        assert main.get("/api/audit", params={"limit": "abc"}).status_code == 400
        assert main.get("/api/audit", params={"limit": "1_0"}).status_code == 400
        assert main.get("/api/audit", params={"offset": "0_0"}).status_code == 400

        usage = main.get("/api/usage")
        assert usage.status_code == 200
        report = usage.json()
        assert report["period_days"] == 90
        assert report["ingest_count"] == 3
        assert report["download_count"] == 1
        assert report["search_count"] >= 1
        assert report["by_media_type"] == {"image": 1, "video": 1, "audio": 1}
        assert report["download_by_variant"]["original"] == 1
        assert report["by_actor"][0]["actor"] == "本机"
        assert report["total_events"] == report["search_count"] + 4
        assert main.get("/api/usage", params={"days": 7}).json()["period_days"] == 7
        assert main.get("/api/usage", params={"days": 0}).status_code == 400
        assert main.get("/api/usage", params={"days": "abc"}).status_code == 400
        assert main.get("/api/usage", params={"days": "1_0"}).status_code == 400

        reindex = main.post("/api/vector/reindex")
        assert reindex.status_code == 503
        assert reindex.json()["error"]["code"] == "MODEL_UNAVAILABLE"
        assert "models" in reindex.json()["error"]["details"]

        read_token = create_token(main, "reader", "read")
        write_token = create_token(main, "writer", "write")
        headers = auth_headers(read_token)
        lan = main.__class__(main.app, base_url="http://127.0.0.1", client=("192.168.1.20", 50000))
        try:
            assert lan.get("/api/health").status_code == 401
            lan_headers = auth_headers(read_token)
            assert lan.get("/api/health", headers=lan_headers).status_code == 200
            assert lan.get("/api/tags", headers=lan_headers).status_code == 200
            assert lan.get("/api/vocabulary", headers=lan_headers).status_code == 200
            assert lan.get("/api/audit", headers=lan_headers).status_code == 403
            assert lan.get("/api/usage", headers=lan_headers).status_code == 403
            assert lan.post("/api/vector/reindex", headers=lan_headers).status_code == 403
            put_resp = lan.put(
                "/api/vocabulary",
                headers=lan_headers,
                json={"version": 1, "groups": [], "aliases": {}, "forbidden": []},
            )
            assert put_resp.status_code == 403
            assert put_resp.json()["error"]["details"]["reason"] == "host_only"
            assert lan.get("/api/assets", headers=lan_headers).status_code == 200
            assert lan.get(f"/api/assets/{asset_id}", headers=lan_headers).status_code == 200
            assert (
                lan.patch(f"/api/assets/{asset_id}", headers=lan_headers, json={"caption": "越权修改"}).status_code
                == 403
            )
            assert lan.post(f"/api/assets/{asset_id}/archive", headers=lan_headers).status_code == 403
            assert (
                lan.post(
                    f"/api/assets/{asset_id}/purge", headers=lan_headers, json={"confirm_asset_id": asset_id}
                ).status_code
                == 403
            )
            writer_headers = auth_headers(write_token)
            assert (
                lan.post(
                    f"/api/assets/{asset_id}/purge", headers=writer_headers, json={"confirm_asset_id": asset_id}
                ).status_code
                == 403
            )
            assert lan.post(f"/api/assets/{asset_id}/restore", headers=writer_headers).status_code == 403
            assert headers["Authorization"].startswith("Bearer ")
        finally:
            lan.close()
