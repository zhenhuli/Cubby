"""阶段 4 故障注入测试：编码器非法输出、删除竞态、缓存损坏与恢复。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from cubby_library.embedding.provider import EncoderSet
from cubby_library.storage.db import connect
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder
from tests.helpers import create_image, harness, image_bytes, make_home, tool_err, tool_ok

FloatArray = NDArray[np.float32]


class InvalidTextEncoder:
    model_name = "bge-small-zh-v1.5"

    def __init__(self, mode: str) -> None:
        self.mode = mode

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        if self.mode == "nan":
            return np.asarray([[float("nan"), 1.0]], dtype=np.float32)
        if self.mode == "zero":
            return np.zeros((1, 16), dtype=np.float32)
        if self.mode == "shape":
            return np.ones((2, 16), dtype=np.float32)
        return np.asarray([], dtype=np.float32)


def test_invalid_encoder_outputs_mark_failed_then_recover(tmp_path: Path) -> None:
    for mode in ("nan", "zero", "shape", "empty"):
        home = make_home(tmp_path / mode)
        with harness(home, encoders=EncoderSet(InvalidTextEncoder(mode), FakeImageEncoder())) as (ctx, main, files):
            image = create_image(main, files, caption="窗台上的橘猫", tags=["室内", "暖光", "治愈"])["asset"]
            assert ctx.services.vectors.wait_idle(5.0)
            fetched = tool_ok(main, "get_asset", {"asset_id": image["asset_id"]})
            assert fetched["vector_status"] == {"text": "failed", "image": "ready"}
            health = main.get("/api/health").json()
            assert health["retrieval"]["failed_vectors"]["text"] == 1
            assert health["retrieval"]["pending_vectors"]["text"] == 0
            failure = main.post("/api/vector/reindex")
            assert failure.status_code == 200
            assert ctx.services.vectors.wait_idle(5.0)
            retried = tool_ok(main, "get_asset", {"asset_id": image["asset_id"]})
            assert retried["vector_status"]["text"] == "failed"
        with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, _files):
            assert ctx.services.vectors.wait_idle(5.0)
            recovered = tool_ok(main, "get_asset", {"asset_id": image["asset_id"]})
            assert recovered["vector_status"] == {"text": "ready", "image": "ready"}
            assert main.get("/api/health").json()["retrieval"]["failed_vectors"] == {"text": 0, "image": 0}


def test_missing_queued_asset_and_purge_before_worker_are_safe(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder()), start_worker=False) as (
        ctx,
        main,
        files,
    ):
        image = create_image(main, files, caption="窗台上的橘猫")["asset"]
        tool_ok(main, "archive_asset", {"asset_id": image["asset_id"]})
        tool_ok(main, "delete_asset", {"asset_id": image["asset_id"], "confirm_asset_id": image["asset_id"]})
        ctx.services.vectors.enqueue("as_ffffffffffff")
        ctx.services.vectors.worker.start()
        assert ctx.services.vectors.wait_idle(5.0)
        conn = connect(home / "data" / "library.db")
        try:
            assert conn.execute("SELECT COUNT(*) AS c FROM asset_embeddings").fetchone()["c"] == 0
            assert conn.execute("SELECT COUNT(*) AS c FROM vector_failures").fetchone()["c"] == 0
        finally:
            conn.close()
        assert tool_ok(main, "search_assets", {"query": "橘猫"})["total"] == 0


def test_embedding_dimension_mismatch_returns_storage_error(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        image = create_image(main, files, caption="窗台上的橘猫", tags=["室内", "暖光", "治愈"])["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        conn = connect(home / "data" / "library.db")
        try:
            conn.execute(
                "UPDATE asset_embeddings SET dim=8, vec=? WHERE asset_id=? AND modality='text'",
                (b"\x00" * 32, image["asset_id"]),
            )
            conn.commit()
        finally:
            conn.close()
        ctx.services.vectors.invalidate()
        error = tool_err(main, "search_assets", {"query": "喵星人"})
        assert error["code"] == "STORAGE_ERROR"
        assert "维度" in error["message"] or "维度" in error["hint"]
        assert main.get("/api/health").status_code == 200
        # 重新建档后 worker 按模型/hash 跳过损坏行，但错误可被隔离；删除该行再 reindex 可恢复
        conn = connect(home / "data" / "library.db")
        try:
            conn.execute("DELETE FROM asset_embeddings WHERE asset_id=? AND modality='text'", (image["asset_id"],))
            conn.commit()
        finally:
            conn.close()
        assert main.post("/api/vector/reindex").status_code == 200
        assert ctx.services.vectors.wait_idle(5.0)
        assert tool_ok(main, "search_assets", {"query": "喵星人"})["total"] == 1


def test_search_with_cache_corrupted_image_blob_and_cache_reload(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        asset = create_image(main, files, data=image_bytes(color=(40, 60, 220)), caption="海报主视觉")["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        assert tool_ok(main, "search_assets", {"query": "蓝色"})["total"] == 1
        conn = connect(home / "data" / "library.db")
        try:
            conn.execute(
                "UPDATE asset_embeddings SET vec=x'01' WHERE asset_id=? AND modality='image'", (asset["asset_id"],)
            )
            conn.commit()
        finally:
            conn.close()
        ctx.services.vectors.invalidate("text")
        ctx.services.vectors.invalidate("image")
        # 文本缓存失效不影响图像缓存；清空图像后查询报 STORAGE_ERROR 而非崩溃
        broken = tool_err(main, "search_assets", {"query": "蓝色"})
        assert broken["code"] == "STORAGE_ERROR"
        assert main.get("/api/health").status_code == 200
