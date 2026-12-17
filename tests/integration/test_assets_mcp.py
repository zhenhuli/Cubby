from __future__ import annotations

from pathlib import Path
from typing import Any

from cubby_library.errors import CubbyError
from cubby_library.storage.audit import list_audit
from cubby_library.storage.db import connect
from tests.helpers import (
    DEFAULT_DESCRIPTION,
    audio_create_payload,
    create_audio,
    create_image,
    create_video,
    harness,
    image_bytes,
    image_create_payload,
    make_home,
    mcp_result,
    sha256_hex,
    tool_err,
    tool_ok,
    upload_object,
    video_create_payload,
)


def _asset_keys(conn: Any) -> set[str]:
    rows = conn.execute("SELECT asset_key FROM assets").fetchall()
    return {str(row["asset_key"]) for row in rows}


def test_create_image_flow_and_fields(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        data = image_bytes("PNG", (80, 60))
        result = create_image(main, files, data, source_filename="C:\\tmp\\我的 猫.png")
        assert result["duplicate"] is False and result["idempotent"] is False
        asset = result["asset"]
        assert asset["asset_id"].startswith("as_") and len(asset["asset_id"]) == 15
        assert asset["media_type"] == "image" and asset["category"] == ""
        assert asset["owner"] == "本机" and asset["status"] == "active" and asset["revision"] == 1
        assert asset["file_hash"] == sha256_hex(data)
        assert asset["technical"]["mime"] == "image/png"
        assert asset["technical"]["size_bytes"] == len(data)
        assert asset["technical"]["width"] == 80 and asset["technical"]["height"] == 60
        assert asset["technical"]["source_filename"] == "我的 猫.png"
        assert asset["vector_status"] == {"text": "unavailable", "image": "unavailable"}
        assert result["vector_status"] == asset["vector_status"]
        assert asset["tags"] == ["测试", "图片"]
        assert asset["extra_keywords"] == ["样例"]
        conn = connect(ctx.db_path)
        try:
            audit = list_audit(conn, action="asset.create")
            assert len(audit) == 1 and audit[0].asset_id == asset["asset_id"]
        finally:
            conn.close()


def test_create_video_and_audio_templates(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        video = create_video(main, files, category="raw")["asset"]
        assert video["media_type"] == "video" and video["category"] == "raw"
        assert video["technical"]["duration"] == 8.5 and video["technical"]["width"] == 1920
        assert video["preview_key"].startswith("previews/")
        bgm = create_audio(main, files, "bgm")["asset"]
        assert bgm["category"] == "bgm" and bgm["technical"]["duration"] == 12.5
        voice = create_audio(main, files, "voice")["asset"]
        assert voice["category"] == "voice" and voice["transcript"]
        sfx = create_audio(main, files, "sfx")["asset"]
        assert sfx["category"] == "sfx"


def test_validation_errors_and_hash_mismatch(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        issued = upload_object(files, main, "asset", "image/png", image_bytes())
        bad = image_create_payload(str(issued["object_key"]), caption="x")
        error = tool_err(main, "create_asset", bad)
        assert error["code"] == "INVALID_ARGUMENT"
        assert error["details"]["guide"] == "ingest"
        assert any(item["field"] == "caption" for item in error["details"]["errors"])
        mismatch = image_create_payload(str(issued["object_key"]), file_hash="0" * 64)
        error = tool_err(main, "create_asset", mismatch)
        assert error["code"] == "INVALID_ARGUMENT"
        assert error["details"]["reason"] == "hash_mismatch"
        missing_error = tool_err(main, "create_asset", image_create_payload("images/2026/12/aaaaaaaaaaaa.png"))
        assert missing_error["code"] == "INVALID_ARGUMENT"
        assert missing_error["details"]["errors"][0]["field"] == "asset_key"
        image_with_technical = image_create_payload(str(issued["object_key"]), technical={"duration": 1.0})
        assert tool_err(main, "create_asset", image_with_technical)["code"] == "INVALID_ARGUMENT"
        image_with_transcript = image_create_payload(str(issued["object_key"]), transcript="不该出现")
        assert tool_err(main, "create_asset", image_with_transcript)["code"] == "INVALID_ARGUMENT"


def test_video_and_audio_cross_field_rules(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        video_data = b"\x00\x00\x00\x18ftypmp42" + b"\x02" * 20
        issued = upload_object(files, main, "asset", "video/mp4", video_data)
        no_preview = video_create_payload(str(issued["object_key"]), "previews/2026/12/aaaaaaaaaaaa.jpg")
        error = tool_err(main, "create_asset", no_preview)
        assert error["code"] == "INVALID_ARGUMENT" and error["details"]["errors"][0]["field"] == "preview_key"
        audio_data = b"ID3" + b"\x03" * 30
        audio_issued = upload_object(files, main, "asset", "audio/mpeg", audio_data)
        voice_missing = audio_create_payload(str(audio_issued["object_key"]), "voice", transcript="")
        error = tool_err(main, "create_asset", voice_missing)
        assert error["code"] == "INVALID_ARGUMENT"
        assert any(item["field"] == "transcript" for item in error["details"]["errors"])
        bad_category = audio_create_payload(str(audio_issued["object_key"]), "bgm")
        bad_category["category"] = "clip"
        assert tool_err(main, "create_asset", bad_category)["code"] == "INVALID_ARGUMENT"


def test_duplicate_active_and_archived_cleanup(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        data = image_bytes()
        first = create_image(main, files, data)["asset"]
        again = upload_object(files, main, "asset", "image/png", data)
        payload = image_create_payload(str(again["object_key"]), file_hash=sha256_hex(data))
        result = tool_ok(main, "create_asset", payload)
        assert result["duplicate"] is True and result["idempotent"] is True
        assert result["asset"]["asset_id"] == first["asset_id"]
        assert result["notes"] == []
        conn = connect(ctx.db_path)
        try:
            assert len(_asset_keys(conn)) == 1
        finally:
            conn.close()
        assert not (home / "data" / "objects" / str(again["object_key"])).exists()
        archived = tool_ok(main, "archive_asset", {"asset_id": first["asset_id"]})
        assert archived["status"] == "archived" and archived["archived_at"]
        third = upload_object(files, main, "asset", "image/png", data)
        result2 = tool_ok(main, "create_asset", image_create_payload(str(third["object_key"])))
        assert result2["duplicate"] is True
        assert result2["asset"]["status"] == "archived"
        assert "duplicate_archived" in result2["notes"]
        assert not (home / "data" / "objects" / str(third["object_key"])).exists()


def test_find_duplicate_and_get_asset(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        data = image_bytes()
        asset = create_image(main, files, data)["asset"]
        by_hash = tool_ok(main, "find_duplicate", {"file_hash": sha256_hex(data)})
        assert by_hash["duplicate"] is True and by_hash["asset"]["asset_id"] == asset["asset_id"]
        by_key = tool_ok(main, "find_duplicate", {"asset_key": asset["asset_key"]})
        assert by_key["found"] is True
        missing = tool_ok(main, "find_duplicate", {"file_hash": "a" * 64})
        assert missing == {"duplicate": False, "found": False, "asset": None, "notes": []}
        error = tool_err(main, "find_duplicate", {})
        assert error["code"] == "INVALID_ARGUMENT"
        fetched = tool_ok(main, "get_asset", {"asset_id": asset["asset_id"]})
        assert fetched["asset_id"] == asset["asset_id"]
        not_found = tool_err(main, "get_asset", {"asset_id": "as_000000000000"})
        assert not_found["code"] == "NOT_FOUND"


def test_update_asset_fields_revision_and_audit(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        asset = create_image(main, files)["asset"]
        asset_id = asset["asset_id"]
        updated = tool_ok(
            main,
            "update_asset",
            {
                "asset_id": asset_id,
                "caption": "更新后的标题",
                "description": DEFAULT_DESCRIPTION + "补充说明",
                "tags": ["新标签", "室内"],
                "extra_keywords": ["新关键词"],
                "attributes": {"景别": "特写"},
                "if_revision": 1,
            },
        )
        assert updated["revision"] == 2 and updated["caption"] == "更新后的标题"
        assert updated["tags"] == ["新标签", "室内"]
        assert updated["extra_keywords"] == ["新关键词"]
        search = tool_ok(main, "search_assets", {"query": "新关键词"})
        assert search["total"] == 1
        old_tag = tool_ok(main, "search_assets", {"tags": ["测试"]})
        assert old_tag["total"] == 0
        stale = tool_err(main, "update_asset", {"asset_id": asset_id, "caption": "冲突标题", "if_revision": 1})
        assert stale["code"] == "REVISION_CONFLICT"
        assert stale["details"]["current_revision"] == 2
        immutable = tool_err(main, "update_asset", {"asset_id": asset_id, "technical": {"duration": 1.0}})
        assert immutable["code"] == "INVALID_ARGUMENT"
        noop = tool_ok(main, "update_asset", {"asset_id": asset_id, "if_revision": 2})
        assert noop["revision"] == 2
        same_value = tool_ok(main, "update_asset", {"asset_id": asset_id, "caption": "更新后的标题"})
        assert same_value["revision"] == 2
        empty_patch = tool_ok(main, "update_asset", {"asset_id": asset_id})
        assert empty_patch["revision"] == 2
        conn = connect(ctx.db_path)
        try:
            entries = list_audit(conn, action="asset.update")
            assert entries and entries[0].detail["changes"]["caption"]["old"] == "测试图片标题"
        finally:
            conn.close()


def test_update_cross_field_rules(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        video = create_video(main, files)["asset"]
        video_id = video["asset_id"]
        cleared = tool_err(main, "update_asset", {"asset_id": video_id, "preview_key": None})
        assert cleared["code"] == "INVALID_ARGUMENT" and cleared["details"]["errors"][0]["field"] == "preview_key"
        bad_category = tool_err(main, "update_asset", {"asset_id": video_id, "category": "bgm"})
        assert bad_category["code"] == "INVALID_ARGUMENT"
        recat = tool_ok(main, "update_asset", {"asset_id": video_id, "category": ""})
        assert recat["category"] == "clip"
        audio = create_audio(main, files, "bgm")["asset"]
        voice_err = tool_err(main, "update_asset", {"asset_id": audio["asset_id"], "category": "voice"})
        assert voice_err["code"] == "INVALID_ARGUMENT"
        assert voice_err["details"]["errors"][0]["field"] == "transcript"
        voice_ok = tool_ok(
            main, "update_asset", {"asset_id": audio["asset_id"], "category": "voice", "transcript": "逐字稿内容"}
        )
        assert voice_ok["category"] == "voice"
        image = create_image(main, files)["asset"]
        image_errors = [
            {"asset_id": image["asset_id"], "transcript": "非空"},
            {"asset_id": image["asset_id"], "preview_key": "previews/2026/12/aaaaaaaaaaaa.jpg"},
            {"asset_id": image["asset_id"], "proxy_key": "proxies/2026/12/aaaaaaaaaaaa.mp4"},
            {"asset_id": image["asset_id"], "category": "clip"},
        ]
        for patch in image_errors:
            assert tool_err(main, "update_asset", patch)["code"] == "INVALID_ARGUMENT"
        video_preview = video["preview_key"]
        replaced = tool_ok(main, "update_asset", {"asset_id": video_id, "preview_key": video_preview})
        assert replaced["preview_key"] == video_preview
        proxy_err = tool_err(
            main, "update_asset", {"asset_id": video_id, "proxy_key": "proxies/2026/12/bbbbbbbbbbbb.jpg"}
        )
        assert proxy_err["code"] == "INVALID_ARGUMENT"


def test_archive_restore_purge_lifecycle(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        asset = create_image(main, files)["asset"]
        asset_id = asset["asset_id"]
        archived = tool_ok(main, "archive_asset", {"asset_id": asset_id})
        assert archived["status"] == "archived" and archived["revision"] == 2
        again = tool_ok(main, "archive_asset", {"asset_id": asset_id})
        assert again["revision"] == 2
        assert tool_ok(main, "search_assets", {})["total"] == 0
        archived_list = tool_ok(main, "search_assets", {"status": "archived"})
        assert archived_list["total"] == 1
        restored = tool_ok(main, "restore_asset", {"asset_id": asset_id})
        assert restored["status"] == "active" and restored["archived_at"] is None and restored["revision"] == 3
        not_archived = tool_err(main, "restore_asset", {"asset_id": asset_id})
        assert not_archived["code"] == "INVALID_ARGUMENT"
        purge_active = tool_err(main, "delete_asset", {"asset_id": asset_id, "confirm_asset_id": asset_id})
        assert purge_active["code"] == "INVALID_ARGUMENT"
        tool_ok(main, "archive_asset", {"asset_id": asset_id})
        wrong_confirm = tool_err(main, "delete_asset", {"asset_id": asset_id, "confirm_asset_id": "as_000000000000"})
        assert wrong_confirm["code"] == "INVALID_ARGUMENT"
        purged = tool_ok(main, "delete_asset", {"asset_id": asset_id, "confirm_asset_id": asset_id})
        assert purged["ok"] is True and purged["asset_id"] == asset_id
        assert purged["deleted_objects"] == [asset["asset_key"]]
        assert not (home / "data" / "objects" / str(asset["asset_key"])).exists()
        assert tool_err(main, "get_asset", {"asset_id": asset_id})["code"] == "NOT_FOUND"
        conn = connect(ctx.db_path)
        try:
            assert len(_asset_keys(conn)) == 0
            purge_audit = list_audit(conn, action="asset.purge")
            assert purge_audit and purge_audit[0].detail["asset_id"] == asset_id
            assert purge_audit[0].detail["file_hash"] == asset["file_hash"]
        finally:
            conn.close()


def test_service_direct_error_paths(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        asset = create_image(main, files)["asset"]
        services = ctx.services
        try:
            services.assets.find_duplicate()
            raise AssertionError("should fail")
        except CubbyError as exc:
            assert exc.code == "INVALID_ARGUMENT"
        try:
            services.assets.get_asset("as_ffffffffffff")
            raise AssertionError("should fail")
        except CubbyError as exc:
            assert exc.code == "NOT_FOUND"
        missing_update = tool_err(main, "update_asset", {"asset_id": "as_ffffffffffff", "caption": "不存在"})
        assert missing_update["code"] == "NOT_FOUND"
        missing_archive = tool_err(main, "archive_asset", {"asset_id": "as_ffffffffffff"})
        assert missing_archive["code"] == "NOT_FOUND"
        missing_restore = tool_err(main, "restore_asset", {"asset_id": "as_ffffffffffff"})
        assert missing_restore["code"] == "NOT_FOUND"
        missing_purge = tool_err(
            main, "delete_asset", {"asset_id": "as_ffffffffffff", "confirm_asset_id": "as_ffffffffffff"}
        )
        assert missing_purge["code"] == "NOT_FOUND"
        assert asset["asset_id"]
        assert mcp_result(main, "library_health")["isError"] is False
