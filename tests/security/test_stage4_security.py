"""阶段 4 安全测试：reindex 主机权限、模型名路径穿越与错误脱敏。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from cubby_library.config import load_config
from cubby_library.embedding import manifest
from cubby_library.embedding.provider import EncoderProvider, EncoderSet
from cubby_library.errors import CubbyError
from cubby_library.interfaces.context import build_context
from cubby_library.interfaces.rest.app import create_app
from cubby_library.storage.db import connect
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder
from tests.helpers import auth_headers, create_image, create_token, harness, host_headers, make_home, tool_err


def test_reindex_requires_host_and_rejects_lan_tokens(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    context = build_context(home)
    app = create_app(context=context)
    host_client = TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000), headers=host_headers(context)
    )
    lan = TestClient(app, base_url="http://127.0.0.1", client=("192.168.1.50", 50000))
    try:
        read_token = create_token(host_client, "只读", "read")
        write_token = create_token(host_client, "读写", "write")
        for token in (read_token, write_token):
            denied = lan.post("/api/vector/reindex", headers=auth_headers(token))
            assert denied.status_code == 403
            assert denied.json()["error"]["code"] == "FORBIDDEN"
        anonymous = lan.post("/api/vector/reindex")
        assert anonymous.status_code == 401
    finally:
        host_client.close()
        lan.close()
        context.close()


def test_model_name_path_traversal_blocked(tmp_path: Path, monkeypatch: Any) -> None:
    home = make_home(tmp_path)
    config_path = home / "config" / "cubby.json"
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    raw["vector"] = {"mode": "on", "text_model": "../escape", "image_model": "ok-model"}
    config_path.write_text(json.dumps(raw), encoding="utf-8")
    config = load_config(home, env={})
    prov = EncoderProvider(home, config)
    info = prov.text_info()
    assert info.available is False and "模型名称非法" in info.reason
    with pytest.raises(CubbyError) as blocked:
        manifest.pull_models(home, config, target="text")
    assert blocked.value.code == "INVALID_ARGUMENT"
    assert not (home / "escape").exists()
    with pytest.raises(CubbyError) as blocked_image:
        manifest.pull_models(home, config, target="image", from_dir=tmp_path / "missing")
    assert blocked_image.value.code == "INVALID_ARGUMENT"


def test_vector_error_does_not_leak_home_path(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        created = create_image(main, files, caption="窗台上的橘猫", tags=["室内", "暖光", "治愈"])["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        conn = connect(home / "data" / "library.db")
        try:
            conn.execute(
                "UPDATE asset_embeddings SET vec=x'0000' WHERE asset_id=? AND modality='text'",
                (created["asset_id"],),
            )
            conn.commit()
        finally:
            conn.close()
        ctx.services.vectors.invalidate()
        error = tool_err(main, "search_assets", {"query": "喵星人"})
        serialized = json.dumps(error, ensure_ascii=False)
        assert error["code"] == "STORAGE_ERROR"
        assert str(home) not in serialized and "library.db" not in serialized
        assert "向量缓存" in error["message"]


def test_build_context_worker_lifecycle_closes_cleanly(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    ctx = build_context(home)
    try:
        assert ctx.services.vectors.worker.wait_idle(2.0) is True
        connection = connect(ctx.db_path)
        connection.close()
    finally:
        ctx.close()
        ctx.close()
