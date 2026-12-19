from __future__ import annotations

from pathlib import Path
from typing import Any

from cubby_library.errors import CubbyError
from cubby_library.storage.db import connect
from tests.helpers import (
    create_image,
    create_video,
    harness,
    image_bytes,
    image_create_payload,
    make_home,
    sha256_hex,
    tool_err,
    tool_ok,
    upload_object,
)


def _corrupt_column(db_path: Path, asset_id: str, column: str, value: str) -> None:
    conn = connect(db_path)
    try:
        conn.execute(f"UPDATE assets SET {column}=? WHERE asset_id=?", (value, asset_id))
        conn.commit()
    finally:
        conn.close()


def test_corrupt_json_columns_surface_storage_error_and_health_degraded(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        asset = create_image(main, files)["asset"]
        asset_id = asset["asset_id"]
        for column in ("extra_keywords_json", "attributes_json", "technical_json"):
            _corrupt_column(ctx.db_path, asset_id, column, "{bad")
            error = tool_err(main, "get_asset", {"asset_id": asset_id})
            assert error["code"] == "STORAGE_ERROR"
            assert "Traceback" not in str(error)
            health = main.get("/api/health").json()
            assert health["integrity"]["database"] == "degraded"
            assert "资产 JSON 列损坏" in health["integrity"]["issues"]
            assert main.get("/api/tags").status_code == 200
        _corrupt_column(ctx.db_path, asset_id, "extra_keywords_json", '{"not": "list"}')
        assert tool_err(main, "get_asset", {"asset_id": asset_id})["code"] == "STORAGE_ERROR"
        _corrupt_column(ctx.db_path, asset_id, "extra_keywords_json", "[]")
        _corrupt_column(ctx.db_path, asset_id, "attributes_json", "[]")
        assert tool_err(main, "search_assets", {})["code"] == "STORAGE_ERROR"


def test_corrupt_audit_and_usage_meta(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        create_image(main, files)
        conn = connect(ctx.db_path)
        try:
            conn.execute(
                "INSERT INTO usage_events(ts, event_type, asset_id, query, actor, meta_json) VALUES(?, ?, ?, ?, ?, ?)",
                ("2026-12-17T00:00:00Z", "search", None, "x", "本机", "{bad"),
            )
            conn.execute(
                "INSERT INTO audit_log(ts, actor, action, asset_id, detail_json) VALUES(?, ?, ?, ?, ?)",
                ("2026-12-17T00:00:00Z", "本机", "asset.create", None, "{bad"),
            )
            conn.commit()
        finally:
            conn.close()
        usage = main.get("/api/usage")
        assert usage.status_code == 500 and usage.json()["error"]["code"] == "STORAGE_ERROR"
        audit = main.get("/api/audit")
        assert audit.status_code == 500 and audit.json()["error"]["code"] == "STORAGE_ERROR"


def test_purge_object_delete_failure_and_shared_object(tmp_path: Path, monkeypatch: Any) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        video = create_video(main, files, data=b"\x00\x00\x00\x18ftypmp42" + b"\x31" * 20)["asset"]
        video2 = create_video(main, files, data=b"\x00\x00\x00\x18ftypmp42" + b"\x32" * 20)["asset"]
        shared = tool_ok(main, "update_asset", {"asset_id": video2["asset_id"], "preview_key": video["preview_key"]})
        assert shared["preview_key"] == video["preview_key"]
        tool_ok(main, "archive_asset", {"asset_id": video["asset_id"]})
        original_delete = ctx.services.assets.objects.delete

        def failing_delete(key: str) -> None:
            if key == video["asset_key"]:
                raise CubbyError("STORAGE_ERROR", "模拟删除失败")
            original_delete(key)

        monkeypatch.setattr(ctx.services.assets.objects, "delete", failing_delete)
        purged = tool_ok(main, "delete_asset", {"asset_id": video["asset_id"], "confirm_asset_id": video["asset_id"]})
        assert purged["ok"] is True and purged["warnings"]
        assert purged["deleted_objects"] == []
        assert video["preview_key"] not in purged["deleted_objects"]
        assert (home / "data" / "objects" / str(video["preview_key"])).exists()
        assert (home / "data" / "objects" / str(video["asset_key"])).exists()


def test_duplicate_cleanup_failure_note(tmp_path: Path, monkeypatch: Any) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        data = image_bytes()
        first = create_image(main, files, data)["asset"]
        again = upload_object(files, main, "asset", "image/png", data)
        monkeypatch.setattr(
            ctx.services.assets.objects,
            "delete",
            lambda key: (_ for _ in ()).throw(CubbyError("STORAGE_ERROR", "x")),
        )
        result = tool_ok(
            main, "create_asset", image_create_payload(str(again["object_key"]), file_hash=sha256_hex(data))
        )
        assert result["duplicate"] is True and result["asset"]["asset_id"] == first["asset_id"]
        assert "cleanup_failed" in result["notes"]
        assert (home / "data" / "objects" / str(again["object_key"])).exists()


def test_invalid_vocabulary_file_and_part_file_ignored(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        create_image(main, files)
        parts = home / "data" / "objects" / "partial.part"
        parts.write_bytes(b"x" * 128)
        health = main.get("/api/health").json()
        assert health["overall"]["storage_bytes"] < 128 + 10**6
        base = main.get("/api/health").json()["overall"]["storage_bytes"]
        parts.write_bytes(b"x" * 1000)
        assert main.get("/api/health").json()["overall"]["storage_bytes"] == base
        (home / "config" / "vocabulary.json").write_text("{bad", encoding="utf-8")
        vocab = main.get("/api/vocabulary")
        assert vocab.status_code == 500 and vocab.json()["error"]["code"] == "CONFIG_ERROR"
        health_bad = main.get("/api/health").json()
        assert health_bad["integrity"]["vocabulary_configured"] is False
        assert "词表格式有误" in health_bad["integrity"]["vocabulary_hint"]
        assert "MCP" not in health_bad["integrity"]["vocabulary_hint"]
        put = main.put("/api/vocabulary", json={"version": 1, "groups": [], "aliases": {}, "forbidden": []})
        assert put.status_code == 500
        (home / "config" / "vocabulary.json").unlink()
        assert main.get("/api/vocabulary").json()["version"] == 1


def test_image_decode_errors(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        garbage = upload_object(files, main, "asset", "image/png", b"not an image")
        error = tool_err(main, "create_asset", image_create_payload(str(garbage["object_key"])))
        assert error["code"] == "UNSUPPORTED_MEDIA"
        mismatch_bytes = image_bytes("JPEG")
        mismatch = upload_object(files, main, "asset", "image/png", mismatch_bytes)
        error = tool_err(main, "create_asset", image_create_payload(str(mismatch["object_key"])))
        assert error["code"] == "UNSUPPORTED_MEDIA"
        zero = upload_object(files, main, "asset", "image/png", b"")
        error = tool_err(main, "create_asset", image_create_payload(str(zero["object_key"])))
        assert error["code"] == "INVALID_ARGUMENT"
        assert error["details"]["errors"][0]["field"] == "asset_key"


def test_unexpected_tool_exception_becomes_internal_error(tmp_path: Path, monkeypatch: Any) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, _files):

        def broken_health() -> dict[str, object]:
            raise RuntimeError("boom")

        monkeypatch.setattr(ctx.services.governance, "health", broken_health)
        error = tool_err(main, "library_health", {})
        assert error["code"] == "INTERNAL_ERROR"
        assert "boom" not in str(error) and "Traceback" not in str(error)
