from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from cubby_library.auth.principal import host_principal
from cubby_library.errors import CubbyError
from cubby_library.storage.db import connect
from cubby_library.validation import validate_schema
from tests.helpers import (
    DEFAULT_DESCRIPTION,
    create_image,
    create_video,
    harness,
    image_bytes,
    make_home,
    tool_err,
    tool_ok,
)


def _seed(main: Any, files: Any) -> dict[str, dict[str, Any]]:
    image_a = create_image(
        main,
        files,
        image_bytes("PNG", (40, 30)),
        caption="海边日落延时镜头",
        description=DEFAULT_DESCRIPTION + "海面与晚霞。",
        tags=["海边", "日落"],
        extra_keywords=["晚霞", "暖色"],
        attributes={"品牌": "星海", "景别": "全景"},
        batch_id="b1",
    )["asset"]
    image_b = create_image(
        main,
        files,
        image_bytes("JPEG", (40, 30)),
        caption="窗台橘猫抬头",
        description=DEFAULT_DESCRIPTION + "室内窗台。",
        tags=["猫", "室内"],
        extra_keywords=["橘猫"],
        attributes={"景别": "中景"},
        batch_id="b2",
    )["asset"]
    video_c = create_video(
        main,
        files,
        caption="海边延时视频",
        description=DEFAULT_DESCRIPTION + "视频片段。",
        tags=["海边", "延时"],
        extra_keywords=["空镜"],
        attributes={"景别": "远景"},
        batch_id="b1",
        data=b"\x00\x00\x00\x18ftypmp42" + b"\x0a" * 30,
    )["asset"]
    return {"a": image_a, "b": image_b, "c": video_c}


def test_search_empty_list_filters_pagination_and_schema(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        seeded = _seed(main, files)
        result = tool_ok(main, "search_assets", {})
        validate_schema("search_response.json", result)
        assert result["total"] == 3 and result["zero_hit"] is False
        assert result["notes"] == [] and result["hint"] == ""
        assert all(item["match_reason"]["routes"] == [] for item in result["items"])
        assert tool_ok(main, "search_assets", {"media_type": "video"})["total"] == 1
        assert tool_ok(main, "search_assets", {"category": "clip"})["total"] == 1
        assert tool_ok(main, "search_assets", {"tags": ["海边"]})["total"] == 2
        assert tool_ok(main, "search_assets", {"tags": ["海边", "延时"]})["total"] == 1
        assert tool_ok(main, "search_assets", {"exclude_tags": ["海边"]})["total"] == 1
        assert tool_ok(main, "search_assets", {"batch_id": "b1"})["total"] == 2
        assert tool_ok(main, "search_assets", {"owner": "本机"})["total"] == 3
        assert tool_ok(main, "search_assets", {"duration_min": 5})["total"] == 1
        assert tool_ok(main, "search_assets", {"duration_max": 5})["total"] == 0
        page = tool_ok(main, "search_assets", {"limit": 1, "offset": 1})
        assert page["total"] == 3 and len(page["items"]) == 1 and page["limit"] == 1
        archived = tool_ok(main, "search_assets", {"status": "archived"})
        assert archived["total"] == 0 and archived["zero_hit"] is True and archived["hint"]
        conn = connect(_ctx.db_path)
        try:
            conn.execute(
                "UPDATE assets SET created_at=? WHERE asset_id=?", ("2026-01-01T00:00:00Z", seeded["a"]["asset_id"])
            )
            conn.execute(
                "UPDATE assets SET created_at=? WHERE asset_id=?", ("2026-01-03T00:00:00Z", seeded["b"]["asset_id"])
            )
            conn.execute(
                "UPDATE assets SET created_at=? WHERE asset_id=?", ("2026-01-02T00:00:00Z", seeded["c"]["asset_id"])
            )
            conn.commit()
        finally:
            conn.close()
        asc = tool_ok(main, "search_assets", {"sort": "created_at_asc"})
        desc = tool_ok(main, "search_assets", {"sort": "created_at_desc"})
        assert [item["asset_id"] for item in asc["items"]] == [
            seeded["a"]["asset_id"],
            seeded["c"]["asset_id"],
            seeded["b"]["asset_id"],
        ]
        assert [item["asset_id"] for item in desc["items"]] == [item["asset_id"] for item in reversed(asc["items"])]
        assert tool_ok(main, "search_assets", {"sort": "relevance"})["items"][0]["asset_id"] == seeded["b"]["asset_id"]


def test_search_query_routes_reasons_and_degradation(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, files):
        seeded = _seed(main, files)
        result = tool_ok(main, "search_assets", {"query": "海边日落"})
        validate_schema("search_response.json", result)
        assert result["total"] >= 1 and result["zero_hit"] is False
        matches = [entry for entry in result["items"] if entry["asset_id"] == seeded["a"]["asset_id"]]
        assert len(matches) == 1
        item = matches[0]
        reason = item["match_reason"]
        assert "tag" in reason["routes"] and "fulltext" in reason["routes"]
        assert set(reason["tags"]) == {"海边", "日落"}
        assert {"海边", "日落"} <= set(reason["fulltext_terms"])
        assert reason["exact"] == "caption"
        assert result["notes"] == ["vector: unavailable", "visual: unavailable"]
        assert "向量模型当前不可用" in result["hint"]

        short = tool_ok(main, "search_assets", {"query": "窗台"})
        assert short["total"] == 1
        short_reason = short["items"][0]["match_reason"]
        assert short_reason["routes"] == ["fulltext"]
        assert short_reason["fulltext_terms"] == ["窗台"]
        assert short_reason["exact"] == "caption"

        attr = tool_ok(main, "search_assets", {"query": "星海"})
        assert attr["total"] == 1
        assert attr["items"][0]["match_reason"]["exact"] == "attributes"
        assert attr["items"][0]["match_reason"]["routes"] == ["fulltext"]

        keyword = tool_ok(main, "search_assets", {"query": "晚霞"})
        assert keyword["total"] == 1
        kw_reason = keyword["items"][0]["match_reason"]
        assert "tag" in kw_reason["routes"] and "fulltext" in kw_reason["routes"]
        assert kw_reason["keywords"] == ["晚霞"]
        assert kw_reason["exact"] == "extra_keywords"

        multi = tool_ok(main, "search_assets", {"query": "海边 延时"})
        assert multi["total"] >= 1
        assert seeded["c"]["asset_id"] in {entry["asset_id"] for entry in multi["items"]}

        zero = tool_ok(main, "search_assets", {"query": "完全不存在的关键词xyz"})
        assert zero["total"] == 0 and zero["zero_hit"] is True and zero["items"] == []
        assert "未命中" in zero["hint"]
        assert zero["notes"] == ["vector: unavailable", "visual: unavailable"]

        filter_escape = tool_ok(main, "search_assets", {"query": "100%_离线"})
        assert filter_escape["total"] == 0
        original_query = tool_ok(main, "search_assets", {"query": "海边日落", "sort": "created_at_desc"})
        assert original_query["total"] >= 1
        assert seeded["a"]["asset_id"] in {entry["asset_id"] for entry in original_query["items"]}
        assert tool_ok(main, "search_assets", {"query": "海边", "media_type": "video"})["total"] >= 1
        visible = tool_ok(main, "search_assets", {"query": "海边", "exclude_tags": ["海边"]})
        assert all("海边" not in entry["tags"] for entry in visible["items"])


def test_search_default_excludes_archived_and_reports_corrupt_scoring_row(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        seeded = _seed(main, files)
        image_a = seeded["a"]["asset_id"]
        video_c = seeded["c"]["asset_id"]
        tool_ok(main, "archive_asset", {"asset_id": image_a})
        active = tool_ok(main, "search_assets", {"query": "海边"})
        assert image_a not in {entry["asset_id"] for entry in active["items"]}
        assert video_c in {entry["asset_id"] for entry in active["items"]}
        archived = tool_ok(main, "search_assets", {"query": "海边", "status": "archived"})
        assert image_a in {entry["asset_id"] for entry in archived["items"]}

        conn = connect(ctx.db_path)
        try:
            conn.execute("UPDATE assets SET technical_json='{bad' WHERE asset_id=?", (video_c,))
            conn.commit()
        finally:
            conn.close()
        error = tool_err(main, "search_assets", {"query": "海边"})
        assert error["code"] == "STORAGE_ERROR"


def test_search_invalid_arguments(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        _seed(main, files)
        cases = [
            {"unknown": 1},
            {"limit": 0},
            {"limit": 101},
            {"offset": -1},
            {"media_type": "text"},
            {"sort": "unknown"},
            {"duration_min": -1},
            {"query": "x" * 1001},
        ]
        for payload in cases:
            error_result = tool_err(main, "search_assets", payload)
            assert error_result["code"] == "INVALID_ARGUMENT", payload
        for key in ("duration_min", "duration_max"):
            for value in (float("nan"), float("inf")):
                with pytest.raises(CubbyError) as excinfo:
                    ctx.services.search.search(host_principal(), {key: value})
                assert excinfo.value.code == "INVALID_ARGUMENT"
                assert excinfo.value.details["errors"][0]["field"] == key
