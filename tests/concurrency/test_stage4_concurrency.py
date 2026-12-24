"""阶段 4 并发测试：并发入库/搜索/更新与向量 worker 缓存一致。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from cubby_library.auth.principal import host_principal
from cubby_library.embedding.compose import text_hash
from cubby_library.embedding.provider import EncoderSet
from cubby_library.storage.assets import get_asset_row, get_asset_tags, list_asset_ids
from cubby_library.storage.db import connect
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder, composed_text_for
from tests.helpers import create_image, harness, image_bytes, image_create_payload, make_home, sha256_hex, upload_object


def test_concurrent_create_search_and_worker_consistency(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    encoders = EncoderSet(FakeTextEncoder(), FakeImageEncoder())
    with harness(home, encoders=encoders) as (ctx, _main, files):
        prepared: list[dict[str, Any]] = []
        for index in range(8):
            content = image_bytes(color=(40 + index * 15, 60, 200 - index * 10)) + bytes([index])
            issued = upload_object(files, _main, "asset", "image/png", content)
            prepared.append(
                image_create_payload(
                    str(issued["object_key"]),
                    caption=f"海边的橘猫场景{index}",
                    file_hash=sha256_hex(content),
                    tags=["并发", "测试", "素材"],
                )
            )
        principal = host_principal()

        def create(payload: dict[str, Any]) -> str:
            created = ctx.services.assets.create_asset(principal, payload)
            return str(created["asset"]["asset_id"])

        def search() -> int:
            result = ctx.services.search.search(principal, {"query": "喵星人", "limit": 50})
            return int(result["total"])

        with ThreadPoolExecutor(max_workers=6) as pool:
            create_futures = [pool.submit(create, payload) for payload in prepared]
            search_futures = [pool.submit(search) for _ in range(6)]
            asset_ids = [future.result() for future in create_futures]
            counts = [future.result() for future in search_futures]
        assert len(set(asset_ids)) == 8
        assert all(count <= 8 for count in counts)
        assert ctx.services.vectors.wait_idle(10.0)
        final = ctx.services.search.search(principal, {"query": "喵星人", "limit": 50})
        assert final["total"] == 8 and final["notes"] == []
        assert main_get_counts(ctx) == 8


def main_get_counts(ctx: Any) -> int:
    conn = connect(ctx.db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM asset_embeddings WHERE modality='text' AND view='full'"
        ).fetchone()
    finally:
        conn.close()
    return int(row["c"])


def test_concurrent_updates_notify_worker_final_state_consistent(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    encoders = EncoderSet(FakeTextEncoder(), FakeImageEncoder())
    with harness(home, encoders=encoders) as (ctx, main, files):
        asset = create_image(main, files, caption="初始标题", tags=["测试", "图片", "素材"])["asset"]
        asset_id = asset["asset_id"]
        assert ctx.services.vectors.wait_idle(5.0)
        principal = host_principal()

        def update(caption: str) -> dict[str, Any]:
            return ctx.services.assets.update_asset(principal, asset_id, {"caption": caption})

        captions = ["海边日落一", "海边日落二", "窗台上的橘猫", "轻音乐背景"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(update, captions))
        assert all(isinstance(item, dict) for item in results)
        assert ctx.services.vectors.wait_idle(10.0)
        conn = connect(ctx.db_path)
        try:
            assert list_asset_ids(conn) == [asset_id]
            row = get_asset_row(conn, asset_id)
            assert row is not None
            tags = get_asset_tags(conn, asset_id)
            expected = text_hash(encoders.text.model_name, composed_text_for(row, tags))  # type: ignore[union-attr]
            stored = conn.execute(
                "SELECT model, dim, text_hash, length(vec) AS blob_len FROM asset_embeddings "
                "WHERE asset_id=? AND modality='text' AND view='full'",
                (asset_id,),
            ).fetchone()
            assert stored is not None and stored["text_hash"] == expected
            assert stored["dim"] == 16 and stored["blob_len"] == 64
        finally:
            conn.close()
        fetched = ctx.services.assets.get_asset(asset_id)
        assert fetched["vector_status"]["text"] == "ready"
        final_caption = row.caption
        result = ctx.services.search.search(principal, {"query": final_caption})
        assert result["notes"] == [] and result["total"] == 1
        assert result["items"][0]["asset_id"] == asset_id
        assert result["items"][0]["match_reason"]["routes"]
