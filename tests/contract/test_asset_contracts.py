from __future__ import annotations

from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.validation.schemas import SCHEMA_NAMES, load_schema, validate_schema

DESCRIPTION = "一只橘猫坐在窗台上，阳光从左侧照进来，背景虚化，画面温暖安静。"
PREVIEW_KEY = "previews/2026/12/abcdef012345.jpg"
PROXY_KEY = "proxies/2026/12/abcdef012345.mp4"


def asset_output(media_type: str = "image", **overrides: Any) -> dict[str, Any]:
    if media_type == "image":
        base: dict[str, Any] = {
            "asset_id": "as_0123456789ab",
            "asset_key": "images/2026/12/abcdef012345.png",
            "file_hash": "a" * 64,
            "media_type": "image",
            "category": "",
            "caption": "窗台上的橘猫",
            "description": DESCRIPTION,
            "tags": ["猫", "室内"],
            "extra_keywords": ["橘猫"],
            "attributes": {"颜色": "橘色", "数量": 2},
            "transcript": "",
            "technical": {
                "mime": "image/png",
                "size_bytes": 1024,
                "source_filename": "cat.png",
                "width": 800,
                "height": 600,
            },
            "preview_key": None,
            "proxy_key": None,
            "owner": "本机",
            "batch_id": "",
            "status": "active",
            "revision": 1,
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T08:00:00Z",
            "archived_at": None,
            "vector_status": {"text": "pending", "image": "pending"},
        }
    elif media_type == "video":
        base = {
            "asset_id": "as_0123456789ac",
            "asset_key": "videos/2026/12/abcdef012346.mp4",
            "file_hash": "b" * 64,
            "media_type": "video",
            "category": "clip",
            "caption": "海边日落延时",
            "description": DESCRIPTION,
            "tags": ["日落", "延时"],
            "extra_keywords": ["海边"],
            "attributes": {},
            "transcript": "",
            "technical": {
                "mime": "video/mp4",
                "size_bytes": 2048,
                "source_filename": "sunset.mp4",
                "duration": 12.5,
                "width": 1920,
                "height": 1080,
            },
            "preview_key": PREVIEW_KEY,
            "proxy_key": None,
            "owner": "本机",
            "batch_id": "batch-1",
            "status": "active",
            "revision": 1,
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T08:00:00Z",
            "archived_at": None,
            "vector_status": {"text": "ready", "image": "ready"},
        }
    else:
        base = {
            "asset_id": "as_0123456789ad",
            "asset_key": "audios/2026/12/abcdef012347.mp3",
            "file_hash": "c" * 64,
            "media_type": "audio",
            "category": "bgm",
            "caption": "轻快钢琴背景乐",
            "description": DESCRIPTION,
            "tags": ["bgm", "钢琴"],
            "extra_keywords": [],
            "attributes": {},
            "transcript": "",
            "technical": {
                "mime": "audio/mpeg",
                "size_bytes": 4096,
                "source_filename": "piano.mp3",
                "duration": 30,
            },
            "preview_key": None,
            "proxy_key": PROXY_KEY,
            "owner": "剪辑-小王",
            "batch_id": "",
            "status": "archived",
            "revision": 2,
            "created_at": "2026-12-17T08:00:00Z",
            "updated_at": "2026-12-17T09:00:00Z",
            "archived_at": "2026-12-17T09:00:00Z",
            "vector_status": {"text": "pending", "image": "unavailable"},
        }
    base.update(overrides)
    return base


def search_item(**overrides: Any) -> dict[str, Any]:
    item = asset_output("image")
    item["match_reason"] = {"routes": ["tag", "fulltext"], "tags": ["猫"], "text_sim": 0.82}
    item.update(overrides)
    return item


def _assert_invalid(name: str, payload: object, field: str, code: str) -> None:
    with pytest.raises(CubbyError) as excinfo:
        validate_schema(name, payload)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    errors = excinfo.value.details["errors"]
    assert any(item["field"] == field and item["code"] == code for item in errors), errors


@pytest.mark.parametrize("name", SCHEMA_NAMES)
def test_required_schema_files_are_valid(name: str) -> None:
    schema = load_schema(name)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == f"https://cubby.local/schema/{name}"


@pytest.mark.parametrize("media_type", ["image", "video", "audio"])
def test_asset_output_valid(media_type: str) -> None:
    validate_schema("asset.json", asset_output(media_type))


@pytest.mark.parametrize(
    ("media_type", "overrides", "field", "code"),
    [
        ("image", {"archived_at": "not-a-time"}, "archived_at", "pattern"),
        ("image", {"asset_id": "bad"}, "asset_id", "pattern"),
        (
            "image",
            {"technical": {"mime": "image/png", "size_bytes": 1, "source_filename": "a.png"}},
            "technical.width",
            "required",
        ),
        (
            "image",
            {
                "technical": {
                    "mime": "image/png",
                    "size_bytes": 1,
                    "source_filename": "a.png",
                    "width": 1,
                    "height": 1,
                    "duration": 1,
                }
            },
            "technical.duration",
            "unknown_field",
        ),
        ("image", {"category": "clip"}, "category", "enum"),
        ("image", {"preview_key": PREVIEW_KEY}, "preview_key", "type"),
        ("image", {"transcript": "x"}, "transcript", "enum"),
        ("video", {"preview_key": None}, "preview_key", "type"),
        ("video", {"category": "bgm"}, "category", "enum"),
        (
            "video",
            {
                "technical": {
                    "mime": "image/png",
                    "size_bytes": 1,
                    "source_filename": "a.mp4",
                    "duration": 1,
                    "width": 1,
                    "height": 1,
                }
            },
            "technical.mime",
            "enum",
        ),
        ("video", {"revision": 0}, "revision", "range"),
        ("audio", {"category": "clip"}, "category", "enum"),
        ("audio", {"status": "deleted"}, "status", "enum"),
        ("audio", {"vector_status": {"text": "unknown", "image": "pending"}}, "vector_status.text", "enum"),
        ("audio", {"extra": 1}, "extra", "unknown_field"),
    ],
)
def test_asset_output_invalid(media_type: str, overrides: dict[str, Any], field: str, code: str) -> None:
    _assert_invalid("asset.json", asset_output(media_type, **overrides), field, code)


def test_asset_output_requires_all_fields() -> None:
    asset = asset_output("image")
    asset.pop("owner")
    _assert_invalid("asset.json", asset, "owner", "required")


def test_asset_list_valid_and_nested_error() -> None:
    validate_schema("asset_list.json", {"items": [asset_output("image")], "total": 1, "limit": 20, "offset": 0})
    validate_schema("asset_list.json", {"items": [], "total": 0, "limit": 1, "offset": 0})
    bad_item = asset_output("image")
    bad_item.pop("caption")
    payload = {"items": [bad_item], "total": 1, "limit": 20, "offset": 0}
    _assert_invalid("asset_list.json", payload, "items.0.caption", "required")
    _assert_invalid(
        "asset_list.json",
        {"items": [], "total": 0, "limit": 101, "offset": 0},
        "limit",
        "range",
    )
    _assert_invalid("asset_list.json", {"items": []}, "total", "required")


def test_search_request_valid() -> None:
    validate_schema("search_request.json", {})
    validate_schema(
        "search_request.json",
        {
            "query": "海边 日落",
            "media_type": "video",
            "category": "clip",
            "tags": ["日落"],
            "exclude_tags": ["广告"],
            "status": "active",
            "owner": "本机",
            "batch_id": "batch-1",
            "duration_min": 0,
            "duration_max": 120.5,
            "limit": 20,
            "offset": 0,
            "sort": "relevance",
        },
    )


@pytest.mark.parametrize(
    ("payload", "field", "code"),
    [
        ({"media_type": "text"}, "media_type", "enum"),
        ({"category": "other"}, "category", "enum"),
        ({"status": "deleted"}, "status", "enum"),
        ({"limit": 0}, "limit", "range"),
        ({"limit": 101}, "limit", "range"),
        ({"offset": -1}, "offset", "range"),
        ({"sort": "random"}, "sort", "enum"),
        ({"tags": ["x" * 41]}, "tags.0", "max_length"),
        ({"query": "q" * 1001}, "query", "max_length"),
        ({"extra": 1}, "extra", "unknown_field"),
    ],
)
def test_search_request_invalid(payload: dict[str, Any], field: str, code: str) -> None:
    _assert_invalid("search_request.json", payload, field, code)


def test_search_response_valid() -> None:
    response = {
        "items": [search_item()],
        "total": 1,
        "limit": 20,
        "offset": 0,
        "notes": ["vector: unavailable"],
        "zero_hit": False,
        "hint": "",
    }
    validate_schema("search_response.json", response)
    validate_schema(
        "search_response.json",
        {"items": [], "total": 0, "limit": 20, "offset": 0, "notes": [], "zero_hit": True, "hint": "无匹配结果"},
    )


@pytest.mark.parametrize(
    ("mutate", "field", "code"),
    [
        (lambda r: r.pop("notes"), "notes", "required"),
        (lambda r: r.update({"zero_hit": "no"}), "zero_hit", "type"),
        (lambda r: r.update({"extra": 1}), "extra", "unknown_field"),
        (lambda r: r["items"][0]["match_reason"].update({"text_sim": 1.5}), "items.0.match_reason.text_sim", "range"),
        (lambda r: r["items"][0]["match_reason"].update({"exact": "none"}), "items.0.match_reason.exact", "enum"),
        (lambda r: r["items"][0]["match_reason"].update({"bad": 1}), "items.0.match_reason.bad", "unknown_field"),
        (lambda r: r["items"][0]["match_reason"].pop("routes"), "items.0.match_reason.routes", "required"),
        (lambda r: r["items"][0].pop("match_reason"), "items.0.match_reason", "required"),
        (lambda r: r["items"][0].pop("tags"), "items.0.tags", "required"),
    ],
)
def test_search_response_invalid(mutate: Any, field: str, code: str) -> None:
    response: dict[str, Any] = {
        "items": [search_item()],
        "total": 1,
        "limit": 20,
        "offset": 0,
        "notes": [],
        "zero_hit": False,
        "hint": "",
    }
    mutate(response)
    _assert_invalid("search_response.json", response, field, code)
