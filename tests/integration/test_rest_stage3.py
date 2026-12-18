from __future__ import annotations

from pathlib import Path

from cubby_library.validation import validate_schema
from tests.helpers import (
    DEFAULT_DESCRIPTION,
    create_image,
    create_video,
    harness,
    image_bytes,
    make_home,
)


def _error(response: object) -> dict[str, object]:
    payload = response.json()  # type: ignore[attr-defined]
    assert "error" in payload
    return payload["error"]


def test_rest_search_list_filters_and_validation(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        asset = create_image(main, files, caption="海边日落延时镜头", tags=["海边", "日落"], batch_id="b1")["asset"]
        create_video(main, files, data=b"\x00\x00\x00\x18ftypmp42" + b"\x0b" * 20)
        listed = main.get("/api/assets")
        assert listed.status_code == 200
        body = listed.json()
        validate_schema("search_response.json", body)
        assert body["total"] == 2
        filtered = main.get("/api/assets", params={"q": "海边", "tags": "海边,日落", "media_type": "image"})
        assert filtered.status_code == 200
        data = filtered.json()
        assert data["total"] >= 1
        assert any(item["asset_id"] == asset["asset_id"] for item in data["items"])
        assert main.get("/api/assets", params=[("tags", "海边"), ("tags", "日落")]).json()["total"] >= 1
        assert main.get("/api/assets", params={"limit": "1", "offset": "1"}).json()["total"] == 2
        assert main.get("/api/assets", params={"duration_min": "5"}).json()["total"] == 1
        bad_unknown = main.get("/api/assets", params={"unknown": "x"})
        assert bad_unknown.status_code == 400 and _error(bad_unknown)["code"] == "INVALID_ARGUMENT"
        bad_number = main.get("/api/assets", params={"limit": "abc"})
        assert bad_number.status_code == 400
        assert _error(bad_number)["details"]["errors"][0]["field"] == "limit"
        bad_float = main.get("/api/assets", params={"duration_min": "abc"})
        assert bad_float.status_code == 400
        bad_numeric_params = (
            {"duration_min": "nan", "field": "duration_min"},
            {"duration_min": "inf", "field": "duration_min"},
            {"duration_max": "nan", "field": "duration_max"},
            {"duration_min": "1_0", "field": "duration_min"},
            {"limit": "1_0", "field": "limit"},
        )
        for params in bad_numeric_params:
            bad_numeric = main.get("/api/assets", params=params)
            assert bad_numeric.status_code == 400, params
            error = _error(bad_numeric)
            assert error["code"] == "INVALID_ARGUMENT", params
            assert error["details"]["errors"][0]["field"] == params["field"], params
        bad_range = main.get("/api/assets", params={"limit": "999"})
        assert bad_range.status_code == 400
        bad_query = main.get("/api/assets", params={"media_type": "text"})
        assert bad_query.status_code == 400


def test_rest_asset_detail_patch_and_lifecycle(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        asset = create_image(main, files)["asset"]
        asset_id = asset["asset_id"]
        detail = main.get(f"/api/assets/{asset_id}")
        assert detail.status_code == 200 and detail.json()["asset_id"] == asset_id
        assert main.get("/api/assets/as_000000000000").status_code == 404
        patched = main.patch(
            f"/api/assets/{asset_id}",
            json={"caption": "新的标题", "description": DEFAULT_DESCRIPTION + "更新", "if_revision": 1},
        )
        assert patched.status_code == 200
        assert patched.json()["revision"] == 2 and patched.json()["caption"] == "新的标题"
        conflict = main.patch(f"/api/assets/{asset_id}", json={"caption": "冲突", "if_revision": 1})
        assert conflict.status_code == 409 and _error(conflict)["code"] == "REVISION_CONFLICT"
        unknown = main.patch(f"/api/assets/{asset_id}", json={"technical": {"duration": 1}})
        assert unknown.status_code == 400
        bad_body = main.patch(f"/api/assets/{asset_id}", content=b"{bad")
        assert bad_body.status_code == 400
        non_finite = main.patch(
            f"/api/assets/{asset_id}",
            content=b'{"attributes":{"score":NaN}}',
            headers={"content-type": "application/json"},
        )
        assert non_finite.status_code == 400
        assert non_finite.json()["error"]["details"]["errors"][0]["field"] == "$"
        assert main.get(f"/api/assets/{asset_id}").status_code == 200
        missing = main.patch("/api/assets/as_000000000000", json={"caption": "x"})
        assert missing.status_code == 404
        archived = main.post(f"/api/assets/{asset_id}/archive")
        assert archived.status_code == 200 and archived.json()["status"] == "archived"
        assert main.get("/api/assets").json()["total"] == 0
        assert main.get("/api/assets", params={"status": "archived"}).json()["total"] == 1
        restored = main.post(f"/api/assets/{asset_id}/restore")
        assert restored.status_code == 200 and restored.json()["status"] == "active"
        assert main.post(f"/api/assets/{asset_id}/restore").status_code == 400
        main.post(f"/api/assets/{asset_id}/archive")
        wrong = main.post(f"/api/assets/{asset_id}/purge", json={"confirm_asset_id": "as_000000000000"})
        assert wrong.status_code == 400
        purged = main.post(f"/api/assets/{asset_id}/purge", json={"confirm_asset_id": asset_id})
        assert purged.status_code == 200 and purged.json()["ok"] is True
        assert main.get(f"/api/assets/{asset_id}").status_code == 404
        assert not (home / "data" / "objects" / asset["asset_key"]).exists()


def test_rest_media_full_range_and_errors(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        content = image_bytes("PNG", (32, 24))
        asset = create_image(main, files, content)["asset"]
        asset_id = asset["asset_id"]
        full = main.get(f"/api/assets/{asset_id}/media")
        assert full.status_code == 200 and full.content == content
        assert full.headers["content-type"].startswith("image/png")
        assert full.headers["accept-ranges"] == "bytes"
        assert int(full.headers["content-length"]) == len(content)
        first = main.get(f"/api/assets/{asset_id}/media", headers={"Range": "bytes=0-9"})
        assert first.status_code == 206 and first.content == content[:10]
        assert first.headers["content-range"] == f"bytes 0-9/{len(content)}"
        tail = main.get(f"/api/assets/{asset_id}/media", headers={"Range": "bytes=10-"})
        assert tail.status_code == 206 and tail.content == content[10:]
        suffix = main.get(f"/api/assets/{asset_id}/media", headers={"Range": "bytes=-5"})
        assert suffix.status_code == 206 and suffix.content == content[-5:]
        clamp = main.get(f"/api/assets/{asset_id}/media", headers={"Range": f"bytes=5-{len(content) + 100}"})
        assert clamp.status_code == 206 and clamp.content == content[5:]
        for bad in ("bytes=abc", f"bytes={len(content)}-", "bytes=0-1,3-4", "items=0-1", "bytes=-0"):
            response = main.get(f"/api/assets/{asset_id}/media", headers={"Range": bad})
            assert response.status_code == 416, bad
            assert response.headers["content-range"] == f"bytes */{len(content)}"
            assert response.json()["error"]["code"] == "INVALID_ARGUMENT"
        missing_variant = main.get(f"/api/assets/{asset_id}/media", params={"variant": "preview"})
        assert missing_variant.status_code == 404
        bad_variant = main.get(f"/api/assets/{asset_id}/media", params={"variant": "other"})
        assert bad_variant.status_code == 400
        assert main.get("/api/assets/as_000000000000/media").status_code == 404
        video = create_video(main, files, data=b"\x00\x00\x00\x18ftypmp42" + b"\x0c" * 20)["asset"]
        preview = main.get(f"/api/assets/{video['asset_id']}/media", params={"variant": "preview"})
        assert preview.status_code == 200 and preview.headers["content-type"].startswith("image/jpeg")
        original = main.get(f"/api/assets/{video['asset_id']}/media")
        assert original.status_code == 200 and original.headers["content-type"].startswith("video/mp4")
        proxy_missing = main.get(f"/api/assets/{video['asset_id']}/media", params={"variant": "proxy"})
        assert proxy_missing.status_code == 404
