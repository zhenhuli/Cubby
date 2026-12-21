"""传图搜图集成测试：REST、MCP、过滤分页、阈值与降级（D-095）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray
from starlette.testclient import TestClient

from cubby_library.auth.principal import host_principal
from cubby_library.embedding.provider import EncoderSet
from cubby_library.errors import CubbyError
from cubby_library.interfaces.rest.app import create_app
from cubby_library.services.image_search import _encode_query_vector, decode_query_image
from cubby_library.validation import validate_schema
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder
from tests.helpers import (
    auth_headers,
    create_image,
    create_token,
    create_video,
    harness,
    image_bytes,
    make_home,
    tool_err,
    tool_ok,
    upload_object,
)

RED = (220, 40, 40)
BLUE = (40, 60, 220)
GREEN = (40, 220, 40)


def _post(
    main: TestClient,
    path: str,
    data: bytes,
    mime: str = "image/png",
    headers: dict[str, str] | None = None,
) -> Any:
    merged = {"Content-Type": mime}
    if headers:
        merged.update(headers)
    return main.post(path, content=data, headers=merged)


def _fake_harness(home: Path, image_encoder: object | None = None) -> Any:
    encoder = image_encoder if image_encoder is not None else FakeImageEncoder()
    return harness(home, encoders=EncoderSet(FakeTextEncoder(), encoder))  # type: ignore[arg-type]


def test_rest_image_search_matches_images_and_video_covers(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    red_bytes = image_bytes(fmt="PNG", color=RED)
    blue_bytes = image_bytes(fmt="PNG", color=BLUE)
    with _fake_harness(home) as (ctx, main, files):
        red = create_image(main, files, red_bytes, caption="红色图片")
        blue = create_image(main, files, blue_bytes, caption="蓝色图片")
        video = create_video(
            main,
            files,
            preview_bytes=image_bytes(fmt="JPEG", color=RED),
            data=b"\x00\x00\x00\x18ftypmp42" + b"\x02" * 32,
            caption="红色封面视频",
        )
        red_id, blue_id, video_id = (red["asset"]["asset_id"], blue["asset"]["asset_id"], video["asset"]["asset_id"])
        assert ctx.services.vectors.wait_idle(10.0)
        anon = TestClient(create_app(context=ctx), base_url="http://127.0.0.1", client=("192.168.1.50", 51000))
        try:
            assert _post(anon, "/api/search/image", red_bytes).status_code == 401
        finally:
            anon.close()
        result = _post(main, "/api/search/image", red_bytes)
        assert result.status_code == 200, result.text
        payload = result.json()
        validate_schema("search_response.json", payload)
        assert payload["total"] == 2 and payload["zero_hit"] is False and payload["hint"] == ""
        assert {item["caption"] for item in payload["items"]} == {"红色图片", "红色封面视频"}
        for item in payload["items"]:
            reason = item["match_reason"]
            assert reason["routes"] == ["visual"] and reason["visual_sim"] == 1.0
            assert reason["text_sim"] is None and reason["exact"] is None
        blue_hit = _post(main, "/api/search/image", blue_bytes).json()
        assert [item["asset_id"] for item in blue_hit["items"]] == [blue_id]
        green_hit = _post(main, "/api/search/image", image_bytes(fmt="PNG", color=GREEN)).json()
        validate_schema("search_response.json", green_hit)
        assert green_hit["total"] == 0 and green_hit["zero_hit"] is True and green_hit["notes"] == []
        assert "未找到画面相似" in green_hit["hint"]
        only_image = _post(main, "/api/search/image?media_type=image", red_bytes).json()
        assert only_image["total"] == 1 and only_image["items"][0]["asset_id"] == red_id
        paged = _post(main, "/api/search/image?limit=1&offset=1", red_bytes).json()
        assert paged["total"] == 2 and len(paged["items"]) == 1
        assert paged["limit"] == 1 and paged["offset"] == 1
        audio = _post(main, "/api/search/image?media_type=audio", red_bytes).json()
        assert audio["total"] == 0 and "音频不参与" in audio["hint"]
        read_token = create_token(main, "只读图搜", "read")
        assert _post(main, "/api/search/image", red_bytes, headers=auth_headers(read_token)).status_code == 200
        tool_ok(main, "archive_asset", {"asset_id": red_id})
        active_hit = _post(main, "/api/search/image", red_bytes).json()
        assert [item["asset_id"] for item in active_hit["items"]] == [video_id]
        archived_hit = _post(main, "/api/search/image?status=archived", red_bytes).json()
        assert [item["asset_id"] for item in archived_hit["items"]] == [red_id]


def test_mcp_search_by_image_uses_preview_upload_key(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    red_bytes = image_bytes(fmt="PNG", color=RED)
    with _fake_harness(home) as (ctx, main, files):
        red = create_image(main, files, red_bytes, caption="红色图片")
        create_image(main, files, image_bytes(fmt="PNG", color=BLUE), caption="蓝色图片")
        assert ctx.services.vectors.wait_idle(10.0)
        key = str(upload_object(files, main, "preview", "image/png", red_bytes)["object_key"])
        result = tool_ok(main, "search_by_image", {"image_key": key})
        validate_schema("search_response.json", result)
        assert [item["asset_id"] for item in result["items"]] == [red["asset"]["asset_id"]]
        assert result["items"][0]["match_reason"]["visual_sim"] == 1.0
        filtered = tool_ok(main, "search_by_image", {"image_key": key, "limit": 1, "offset": 0})
        assert filtered["total"] == 1 and filtered["limit"] == 1
        empty = tool_ok(main, "search_by_image", {"image_key": key, "media_type": "video"})
        assert empty["total"] == 0 and "筛选条件" in empty["hint"]
        bad = tool_err(main, "search_by_image", {"image_key": key, "query": "红色"})
        assert bad["code"] == "INVALID_ARGUMENT" and bad["details"]["guide"] == "search"
        bad_key = tool_err(main, "search_by_image", {"image_key": "images/2026/12/0123456789ab.png"})
        assert bad_key["code"] == "INVALID_ARGUMENT" and bad_key["details"]["guide"] == "search"
        missing = tool_err(main, "search_by_image", {"image_key": "previews/2026/12/0123456789ab.png"})
        assert missing["code"] == "NOT_FOUND"
        wrong_mime = tool_err(main, "search_by_image", {"image_key": "previews/2026/12/0123456789ab.mp4"})
        assert wrong_mime["code"] == "UNSUPPORTED_MEDIA"
        read_token = create_token(main, "只读助手", "read")
        read_ok = tool_ok(main, "search_by_image", {"image_key": key}, headers=auth_headers(read_token))
        assert read_ok["total"] == 1


def test_mcp_search_by_image_rejects_oversized_query(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = make_home(tmp_path)
    red_bytes = image_bytes(fmt="PNG", color=RED)
    with _fake_harness(home) as (_ctx, main, files):
        key = str(upload_object(files, main, "preview", "image/png", red_bytes)["object_key"])
        monkeypatch.setattr("cubby_library.services.image_search.IMAGE_QUERY_MAX_BYTES", 1)
        error = tool_err(main, "search_by_image", {"image_key": key})
        assert error["code"] == "PAYLOAD_TOO_LARGE"


def test_rest_image_search_input_errors_and_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = make_home(tmp_path)
    red = image_bytes(fmt="PNG", color=RED)
    with _fake_harness(home) as (_ctx, main, _files):
        assert _post(main, "/api/search/image", red, mime="text/plain").status_code == 415
        empty = _post(main, "/api/search/image", b"")
        assert empty.status_code == 400 and empty.json()["error"]["details"]["errors"][0]["field"] == "image"
        bad = _post(main, "/api/search/image", b"not an image")
        assert bad.status_code == 415 and bad.json()["error"]["message"] == "图片解码失败"
        mismatch = _post(main, "/api/search/image", red, mime="image/jpeg")
        assert mismatch.status_code == 415 and "不一致" in mismatch.json()["error"]["message"]
        too_big = _post(main, "/api/search/image", b"\x00" * (10 * 1024 * 1024 + 1))
        assert too_big.status_code == 413 and too_big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
        q = _post(main, "/api/search/image?q=红色", red)
        assert q.status_code == 400 and q.json()["error"]["details"]["errors"][0]["field"] == "query"
        sort = _post(main, "/api/search/image?sort=created_at_desc", red)
        assert sort.status_code == 400 and sort.json()["error"]["details"]["errors"][0]["field"] == "sort"
        assert _post(main, "/api/search/image?sort=relevance", red).status_code == 200
        unknown = _post(main, "/api/search/image?foo=bar", red)
        assert unknown.status_code == 400 and unknown.json()["error"]["details"]["errors"][0]["field"] == "foo"
        bad_limit = _post(main, "/api/search/image?limit=0", red)
        assert bad_limit.status_code == 400 and bad_limit.json()["error"]["details"]["errors"][0]["field"] == "limit"
        no_assets = _post(main, "/api/search/image", red)
        assert no_assets.status_code == 200 and "还没有可比较" in no_assets.json()["hint"]
        no_candidates = _post(main, "/api/search/image?media_type=image", red).json()
        assert no_candidates["total"] == 0 and "没有可比较的图片或视频素材" in no_candidates["hint"]
        audio = _post(main, "/api/search/image?media_type=audio", red).json()
        assert audio["total"] == 0 and "音频不参与" in audio["hint"]
        monkeypatch.setattr("cubby_library.services.image_search.IMAGE_QUERY_MAX_PIXELS", 100)
        pixels = _post(main, "/api/search/image", red)
        assert pixels.status_code == 415 and pixels.json()["error"]["message"] == "查询图片像素过大"


def test_rest_image_search_degrades_when_model_missing_or_encode_fails(tmp_path: Path) -> None:
    red = image_bytes(fmt="PNG", color=RED)
    missing = make_home(tmp_path / "missing")
    with harness(missing, encoders=EncoderSet(FakeTextEncoder(), None)) as (_ctx, main, _files):
        result = _post(main, "/api/search/image", red)
        assert result.status_code == 200
        payload = result.json()
        validate_schema("search_response.json", payload)
        assert payload["total"] == 0 and payload["notes"] == ["visual: unavailable"]
        assert "图像模型当前不可用" in payload["hint"]

    class _BrokenImageEncoder(FakeImageEncoder):
        def encode_images(self, images: list[Any]) -> NDArray[np.float32]:
            raise RuntimeError("encoder failed")

    broken = make_home(tmp_path / "broken")
    with harness(broken, encoders=EncoderSet(FakeTextEncoder(), _BrokenImageEncoder())) as (_ctx, main, _files):
        result = _post(main, "/api/search/image", red)
        assert result.status_code == 200
        payload = result.json()
        assert payload["total"] == 0 and payload["notes"] == ["visual: unavailable"]
        assert "查询图片编码失败" in payload["hint"]


def test_image_search_service_direct_validation_and_decode(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    red = image_bytes(fmt="PNG", color=RED)
    with _fake_harness(home) as (ctx, _main, _files):
        principal = host_principal()
        for payload, field in (({"query": "红色"}, "query"), ({"sort": "created_at_desc"}, "sort")):
            with pytest.raises(CubbyError) as excinfo:
                ctx.services.image_search.search_by_image_bytes(principal, red, "image/png", payload)
            assert excinfo.value.code == "INVALID_ARGUMENT"
            assert excinfo.value.details["errors"][0]["field"] == field
    with pytest.raises(CubbyError) as excinfo:
        decode_query_image(b"", "image/gif")
    assert excinfo.value.code == "UNSUPPORTED_MEDIA"
    with pytest.raises(CubbyError) as excinfo:
        decode_query_image(b"", "image/png")
    assert excinfo.value.code == "INVALID_ARGUMENT"
    with pytest.raises(ValueError):
        _encode_query_vector(_ZeroEncoder(), decode_query_image(red, "image/png"))


class _ZeroEncoder(FakeImageEncoder):
    def encode_images(self, images: list[Any]) -> NDArray[np.float32]:
        return np.zeros((len(images), 16), dtype=np.float32)


def test_image_search_does_not_write_assets_or_modify_metadata(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    red = image_bytes(fmt="PNG", color=RED)
    with _fake_harness(home) as (ctx, main, files):
        asset = create_image(main, files, red, caption="红色图片")
        asset_id = asset["asset"]["asset_id"]
        assert ctx.services.vectors.wait_idle(10.0)
        before = main.get(f"/api/assets/{asset_id}").json()
        assert _post(main, "/api/search/image", red).status_code == 200
        after = main.get(f"/api/assets/{asset_id}").json()
        assert after == before
