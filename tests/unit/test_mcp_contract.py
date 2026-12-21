from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest

from cubby_library import __version__
from cubby_library.interfaces.mcp.descriptions import INSTRUCTIONS
from cubby_library.interfaces.mcp.tool_definitions import TOOL_NAMES
from tests.helpers import harness, make_home, tool_err, tool_ok


def _post(client: Any, payload: object, headers: dict[str, str] | None = None) -> Any:
    return client.post("/mcp", json=payload, headers=headers or {})


def test_mcp_initialize_protocol_and_notifications(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, _files):
        init = _post(
            main,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1.0"},
                },
            },
        )
        assert init.status_code == 200
        result = init.json()["result"]
        assert result["protocolVersion"] == "2025-03-26"
        assert result["serverInfo"] == {"name": "cubby-library", "version": __version__}
        assert result["capabilities"]["tools"]["listChanged"] is False
        assert result["instructions"] == INSTRUCTIONS
        assert "get_contract" in result["instructions"] and "duplicate_archived" in result["instructions"]
        assert "update_vocabulary" in result["instructions"]
        assert "search_by_image" in result["instructions"]
        assert len(result["instructions"]) < 3500
        custom = _post(
            main,
            {"jsonrpc": "2.0", "id": "x", "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        )
        assert custom.json()["result"]["protocolVersion"] == "2024-11-05"
        unknown_version = _post(
            main,
            {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}},
        )
        assert unknown_version.json()["result"]["protocolVersion"] == "2025-03-26"
        notified = _post(main, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert notified.status_code == 202 and notified.content == b""
        ping = _post(main, {"jsonrpc": "2.0", "id": 3, "method": "ping"})
        assert ping.json()["result"] == {}
        sse = main.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 4, "method": "ping"},
            headers={"Accept": "text/event-stream"},
        )
        assert sse.status_code == 200 and sse.headers["content-type"].startswith("text/event-stream")
        assert "event: message" in sse.text and '"result": {}' in sse.text


def test_mcp_rejects_non_finite_json_constants(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, _files):
        response = main.post(
            "/mcp",
            content=b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":NaN}}',
            headers={"content-type": "application/json", "accept": "application/json"},
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == -32700


def test_mcp_tools_list_self_description(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, _files):
        listed = _post(main, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tools = listed.json()["result"]["tools"]
        assert tuple(tool["name"] for tool in tools) == TOOL_NAMES
        assert len(tools) == 14
        names = {tool["name"] for tool in tools}
        assert names == {
            "get_contract",
            "library_health",
            "update_vocabulary",
            "find_duplicate",
            "get_upload_url",
            "get_download_url",
            "create_asset",
            "get_asset",
            "update_asset",
            "search_assets",
            "search_by_image",
            "archive_asset",
            "restore_asset",
            "delete_asset",
        }
        for tool in tools:
            assert tool["description"] and len(tool["description"]) >= 20
            schema = tool["inputSchema"]
            assert schema["type"] == "object"
            assert isinstance(schema["properties"], dict)
            assert "additionalProperties" in schema
        descriptions = {tool["name"]: tool["description"] for tool in tools}
        assert "只读" in descriptions["search_assets"]
        assert "只读" in descriptions["search_by_image"]
        assert "image_key" in descriptions["search_by_image"]
        image_search_props = next(t for t in tools if t["name"] == "search_by_image")["inputSchema"]
        assert set(image_search_props["required"]) == {"image_key"}
        assert "image_key" in image_search_props["properties"]
        assert "query" not in image_search_props["properties"]
        assert "sort" not in image_search_props["properties"]
        assert image_search_props["properties"]["image_key"]["pattern"].startswith("^previews/")
        assert "读写" in descriptions["create_asset"]
        assert "仅主机主人" in descriptions["delete_asset"]
        assert "仅主机主人" in descriptions["update_vocabulary"]
        assert "duplicate_archived" in descriptions["create_asset"]
        vocabulary_props = next(t for t in tools if t["name"] == "update_vocabulary")["inputSchema"]
        assert set(vocabulary_props["required"]) == {"version", "groups", "aliases", "forbidden"}
        assert set(vocabulary_props["properties"]) == {"version", "groups", "aliases", "forbidden"}
        assert vocabulary_props["additionalProperties"] is False
        update_props = next(t for t in tools if t["name"] == "update_asset")["inputSchema"]["properties"]
        assert "asset_id" in update_props and "if_revision" in update_props and "caption" in update_props
        create_props = next(t for t in tools if t["name"] == "create_asset")["inputSchema"]["properties"]
        assert "source_filename" in create_props and "technical" in create_props


def test_mcp_protocol_errors_and_batch(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, _files):
        unknown_method = _post(main, {"jsonrpc": "2.0", "id": 1, "method": "nope"})
        assert unknown_method.json()["error"]["code"] == -32601
        unknown_tool = _post(
            main,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "missing", "arguments": {}}},
        )
        assert unknown_tool.json()["error"]["code"] == -32602
        missing_name = _post(main, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {}})
        assert missing_name.json()["error"]["code"] == -32602
        bad_arguments = _post(
            main,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "library_health", "arguments": ["x"]},
            },
        )
        assert bad_arguments.json()["error"]["code"] == -32602
        bad_params = _post(main, {"jsonrpc": "2.0", "id": 5, "method": "ping", "params": []})
        assert bad_params.json()["error"]["code"] == -32602
        bad_message = _post(main, ["not", "object"])
        assert bad_message.status_code == 200
        bad_payload = bad_message.json()
        assert isinstance(bad_payload, list) and bad_payload[0]["error"]["code"] == -32600
        missing_method = _post(main, {"jsonrpc": "2.0", "id": 6})
        assert missing_method.json()["error"]["code"] == -32600
        parse_error = main.post("/mcp", content=b"{bad", headers={"Content-Type": "application/json"})
        assert parse_error.status_code == 400 and parse_error.json()["error"]["code"] == -32700
        empty = main.post("/mcp", content=b"", headers={"Content-Type": "application/json"})
        assert empty.status_code == 400
        batch = _post(
            main,
            [
                {"jsonrpc": "2.0", "id": 7, "method": "ping"},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 8, "method": "tools/list"},
            ],
        )
        assert batch.status_code == 200
        responses = batch.json()
        assert isinstance(responses, list) and len(responses) == 2
        assert responses[0]["id"] == 7 and "tools" in responses[1]["result"]
        only_notifications = _post(main, [{"jsonrpc": "2.0", "method": "notifications/initialized"}])
        assert only_notifications.status_code == 202
        empty_batch = _post(main, [])
        assert empty_batch.status_code == 400


def test_mcp_tool_argument_validation_errors(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, _files):
        extra = tool_err(main, "library_health", {"unknown": 1})
        assert extra["code"] == "INVALID_ARGUMENT"
        assert extra["details"]["errors"][0]["field"] == "unknown"
        missing = tool_err(main, "get_asset", {})
        assert missing["code"] == "INVALID_ARGUMENT"
        bad_pattern = tool_err(main, "get_asset", {"asset_id": "bad"})
        assert bad_pattern["code"] == "INVALID_ARGUMENT"
        bad_list = tool_err(main, "get_contract", {"section": "guides", "names": ["missing"]})
        assert bad_list["code"] == "INVALID_ARGUMENT"
        assert bad_list["details"]["errors"][0]["field"] == "names"
        bad_section = tool_err(main, "get_contract", {"section": "bad"})
        assert bad_section["code"] == "INVALID_ARGUMENT"
        bad_upload = tool_err(main, "get_upload_url", {"purpose": "bad", "mime": "image/png", "size_bytes": 1})
        assert bad_upload["code"] == "INVALID_ARGUMENT"
        legacy_name = tool_err(
            main, "get_upload_url", {"purpose": "asset", "mime": "image/png", "size_bytes": 1, "file_name": "a.png"}
        )
        assert legacy_name["code"] == "INVALID_ARGUMENT"
        assert legacy_name["details"]["errors"][0]["field"] == "file_name"
        bad_download = tool_err(main, "get_download_url", {"asset_id": "as_000000000000"})
        assert bad_download["code"] == "NOT_FOUND"


def test_mcp_internal_error_is_logged_without_leaking_detail(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, _files):

        def boom(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("内部堆栈细节")

        monkeypatch.setattr(ctx.services.assets, "get_asset", boom)
        with caplog.at_level(logging.ERROR, logger="cubby_library.interfaces.mcp.handlers"):
            error = tool_err(main, "get_asset", {"asset_id": "as_000000000000"})
        assert error["code"] == "INTERNAL_ERROR"
        assert "内部堆栈细节" not in json.dumps(error, ensure_ascii=False)
        assert "内部堆栈细节" in caplog.text


def test_get_contract_sections_and_versions(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (_ctx, main, _files):
        full = tool_ok(main, "get_contract", {})
        assert full["section"] == "all"
        assert set(full["versions"]) == {"vocabulary", "schemas", "guides"}
        assert isinstance(full["versions"]["vocabulary"], int)
        assert full["vocabulary"]["version"] == 1
        assert "groups" in full["vocabulary"] and "aliases" in full["vocabulary"]
        for required in (
            "asset.json",
            "asset_create.json",
            "asset_update.json",
            "asset_list.json",
            "search_request.json",
            "search_response.json",
            "vocabulary.json",
            "config.json",
        ):
            assert required in full["schemas"]
        guide_names = [guide["name"] for guide in full["guides"]]
        assert guide_names == ["ingest", "search", "inspect", "vocabulary"]
        assert all("content" not in guide for guide in full["guides"])
        assert all(guide["summary"] for guide in full["guides"])

        vocab = tool_ok(main, "get_contract", {"section": "vocabulary"})
        assert vocab["section"] == "vocabulary" and vocab["vocabulary"]["version"] == 1

        one_schema = tool_ok(main, "get_contract", {"section": "schemas", "names": ["asset.json"]})
        assert list(one_schema["schemas"]) == ["asset.json"]

        guides = tool_ok(main, "get_contract", {"section": "guides", "names": ["ingest"]})
        assert guides["section"] == "guides" and len(guides["guides"]) == 1
        ingest = guides["guides"][0]
        assert ingest["name"] == "ingest" and "入库流程" in ingest["content"]
        assert ingest["version"]
        all_guides = tool_ok(main, "get_contract", {"section": "guides"})
        assert len(all_guides["guides"]) == 4
        vocabulary_guides = tool_ok(main, "get_contract", {"section": "guides", "names": ["vocabulary"]})
        vocabulary_guide = vocabulary_guides["guides"][0]
        assert vocabulary_guide["name"] == "vocabulary" and vocabulary_guide["content"]
        for marker in ("get_contract", "update_vocabulary", "version", "groups", "aliases", "forbidden"):
            assert marker in vocabulary_guide["content"]
        assert json.dumps(full, ensure_ascii=False)


def test_shipped_auth_guidance_matches_host_token_model() -> None:
    from cubby_library.interfaces.mcp.tool_definitions import tool_definitions

    root = Path(__file__).resolve().parents[2]
    guides = "\n".join(
        (root / "contracts" / "guides" / name).read_text(encoding="utf-8")
        for name in ("ingest.md", "search.md", "inspect.md", "vocabulary.md")
    )
    tools_text = "\n".join(str(tool["description"]) + str(tool["inputSchema"]) for tool in tool_definitions())
    combined = "\n".join([guides, INSTRUCTIONS, tools_text])
    for stale in ("本机回环", "回环免令牌", "免令牌", "自动主人权限", "回环主人"):
        assert stale not in combined, stale
    assert "内置「本机」主人令牌" in INSTRUCTIONS
    assert "内置「本机」主人令牌" in tools_text
    assert "内置「本机」主人令牌" in guides
    assert "ingest/search/inspect/vocabulary" in tools_text


def test_guide_schema_examples_validate() -> None:
    import re
    from pathlib import Path as _Path

    from cubby_library.validation import validate_schema

    root = _Path(__file__).resolve().parents[2]
    text = (root / "contracts" / "guides" / "ingest.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```json asset_create\n(.*?)```", text, flags=re.S)
    assert len(blocks) == 5
    for block in blocks:
        payload = json.loads(block)
        validate_schema("asset_create.json", payload)
        assert payload["media_type"] in {"image", "video", "audio"}

    vocab_text = (root / "contracts" / "guides" / "vocabulary.md").read_text(encoding="utf-8")
    vocab_blocks = re.findall(r"```json vocabulary\n(.*?)```", vocab_text, flags=re.S)
    assert len(vocab_blocks) == 1
    validate_schema("vocabulary.json", json.loads(vocab_blocks[0]))
