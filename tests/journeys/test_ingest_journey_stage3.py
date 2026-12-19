from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from cubby_library.interfaces.context import build_context
from tests.helpers import (
    DEFAULT_DESCRIPTION,
    auth_headers,
    create_audio,
    create_image,
    create_token,
    harness,
    image_bytes,
    make_home,
    sha256_hex,
    tool_err,
    tool_ok,
    upload_object,
)


def test_agent_video_ingest_to_purge_journey(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        contract = tool_ok(main, "get_contract", {"section": "all"})
        assert contract["versions"]["guides"] and "ingest" in [g["name"] for g in contract["guides"]]
        video_bytes = b"\x00\x00\x00\x18ftypmp42" + b"\x41" * 64
        preview_bytes = image_bytes("JPEG", (40, 30))
        digest = sha256_hex(video_bytes)
        assert tool_ok(main, "find_duplicate", {"file_hash": digest})["duplicate"] is False
        asset_upload = tool_ok(
            main, "get_upload_url", {"purpose": "asset", "mime": "video/mp4", "size_bytes": len(video_bytes)}
        )
        assert files.put(urlsplit(asset_upload["upload_url"]).path, content=video_bytes).status_code == 200
        preview_upload = tool_ok(
            main, "get_upload_url", {"purpose": "preview", "mime": "image/jpeg", "size_bytes": len(preview_bytes)}
        )
        assert files.put(urlsplit(preview_upload["upload_url"]).path, content=preview_bytes).status_code == 200
        payload = {
            "asset_key": asset_upload["object_key"],
            "media_type": "video",
            "caption": "旅程视频片段",
            "description": DEFAULT_DESCRIPTION,
            "tags": ["旅程", "视频"],
            "extra_keywords": ["端到端"],
            "attributes": {"景别": "全景"},
            "technical": {"duration": 5.0, "width": 1280, "height": 720},
            "preview_key": preview_upload["object_key"],
            "file_hash": digest,
            "source_filename": "journey.mp4",
        }
        created = tool_ok(main, "create_asset", payload)
        assert created["duplicate"] is False and created["asset"]["vector_status"]["text"] == "unavailable"
        asset = created["asset"]
        asset_id = asset["asset_id"]
        fetched = tool_ok(main, "get_asset", {"asset_id": asset_id})
        assert fetched["asset_id"] == asset_id and fetched["technical"]["source_filename"] == "journey.mp4"
        found = tool_ok(main, "search_assets", {"query": "旅程视频片段"})
        assert found["total"] >= 1 and found["items"][0]["asset_id"] == asset_id
        assert found["notes"] == ["vector: unavailable", "visual: unavailable"]
        original_dl = tool_ok(main, "get_download_url", {"asset_id": asset_id})
        assert files.get(urlsplit(original_dl["download_url"]).path).content == video_bytes
        preview_dl = tool_ok(main, "get_download_url", {"asset_id": asset_id, "variant": "preview"})
        assert files.get(urlsplit(preview_dl["download_url"]).path).content == preview_bytes
        tool_ok(main, "archive_asset", {"asset_id": asset_id})
        duplicate = tool_ok(main, "find_duplicate", {"file_hash": digest})
        assert duplicate["duplicate"] is True and "duplicate_archived" in duplicate["notes"]
        tool_ok(main, "restore_asset", {"asset_id": asset_id})
        updated = tool_ok(main, "update_asset", {"asset_id": asset_id, "caption": "修订后的视频标题", "if_revision": 3})
        assert updated["revision"] == 4
        tool_ok(main, "archive_asset", {"asset_id": asset_id})
        purged = tool_ok(main, "delete_asset", {"asset_id": asset_id, "confirm_asset_id": asset_id})
        assert purged["ok"] is True and len(purged["deleted_objects"]) == 2
        assert not (home / "data" / "objects" / str(asset["asset_key"])).exists()
        assert not (home / "data" / "objects" / str(asset["preview_key"])).exists()
        assert tool_err(main, "get_asset", {"asset_id": asset_id})["code"] == "NOT_FOUND"


def test_failure_fix_and_retry_journey(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        data = image_bytes()
        issued = upload_object(files, main, "asset", "image/png", data)
        invalid = {
            "asset_key": issued["object_key"],
            "media_type": "image",
            "caption": "x",
            "description": "太短",
            "tags": [],
            "file_hash": "0" * 64,
        }
        error = tool_err(main, "create_asset", invalid)
        assert error["code"] == "INVALID_ARGUMENT"
        assert error["details"]["guide"] == "ingest" and error["details"]["contract_hint"]
        fields = {item["field"] for item in error["details"]["errors"]}
        assert {"caption", "description", "tags"} <= fields
        assert "contract_hint" in error["details"]
        fixed = {
            "asset_key": issued["object_key"],
            "media_type": "image",
            "caption": "修正后的标题",
            "description": DEFAULT_DESCRIPTION,
            "tags": ["修正"],
            "file_hash": sha256_hex(data),
            "source_filename": "cat.png",
        }
        created = tool_ok(main, "create_asset", fixed)
        assert created["duplicate"] is False
        assert created["asset"]["technical"]["source_filename"] == "cat.png"


def test_restart_recovery_assets_tokens_vocab_and_file_url(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        asset = create_image(main, files)["asset"]
        token = create_token(main, "persist", "read")
        main.put(
            "/api/vocabulary",
            json={"version": 1, "groups": [{"name": "主体", "tags": ["人物"]}], "aliases": {}, "forbidden": []},
        )
        tool_ok(main, "archive_asset", {"asset_id": asset["asset_id"]})
        download = tool_ok(main, "get_download_url", {"asset_id": asset["asset_id"]})
        download_path = urlsplit(download["download_url"]).path
        old_key = ctx.session_key
    context = build_context(home)
    assert context.session_key == old_key
    with harness(home, context=context) as (ctx2, main2, files2):
        active_token = ctx2.token_service.get_active(token["token_id"])
        assert active_token is not None and active_token.enabled is True
        assert main2.get("/api/vocabulary").json()["version"] == 2
        archived = tool_ok(main2, "search_assets", {"status": "archived"})
        assert archived["total"] == 1 and archived["items"][0]["asset_id"] == asset["asset_id"]
        restored = tool_ok(main2, "restore_asset", {"asset_id": asset["asset_id"]})
        assert restored["status"] == "active" and restored["revision"] == 3
        assert files2.get(download_path).status_code == 200
        lan = main2.__class__(main2.app, base_url="http://127.0.0.1", client=("192.168.1.20", 50000))
        try:
            health = lan.get("/api/health", headers=auth_headers(token))
            assert health.status_code == 200 and health.json()["overall"]["total_assets"] == 1
            assert health.json()["integrity"]["database"] == "ok"
        finally:
            lan.close()
        created_audio = create_audio(main2, files2, "sfx")["asset"]
        assert created_audio["owner"] == "本机"
