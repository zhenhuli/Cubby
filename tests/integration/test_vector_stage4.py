"""阶段 4 集成测试：向量 worker、缓存失效、失败状态与重启恢复（docs/05 §4）。"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from cubby_library.embedding.compose import image_source_hash, text_hash
from cubby_library.embedding.provider import EncoderSet
from cubby_library.storage.assets import get_asset_row, get_asset_tags, list_asset_ids
from cubby_library.storage.db import connect
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder, composed_text_for
from tests.helpers import (
    create_audio,
    create_image,
    create_video,
    harness,
    image_bytes,
    make_home,
    tool_err,
    tool_ok,
    upload_object,
)

FloatArray = NDArray[np.float32]


class CountingTextEncoder:
    def __init__(self) -> None:
        self.inner = FakeTextEncoder()
        self.model_name = self.inner.model_name
        self.calls = 0

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        self.calls += 1
        return self.inner.encode_texts(texts)


class CountingImageEncoder:
    def __init__(self) -> None:
        self.inner = FakeImageEncoder()
        self.model_name = self.inner.model_name
        self.calls = 0

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        return self.inner.encode_texts(texts)

    def encode_images(self, images: Sequence[Any]) -> FloatArray:
        self.calls += 1
        return self.inner.encode_images(images)


class FailingTextEncoder:
    model_name = "bge-small-zh-v1.5"

    def __init__(self) -> None:
        self.calls = 0

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        self.calls += 1
        raise RuntimeError("simulated encoder failure")


def _embedding_rows(home: Path) -> list[dict[str, Any]]:
    conn = connect(home / "data" / "library.db")
    try:
        rows = conn.execute(
            "SELECT asset_id, modality, model, dim, text_hash, length(vec) AS blob_len FROM asset_embeddings "
            "WHERE view='full' ORDER BY asset_id, modality"
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def test_worker_encodes_media_and_handles_updates_and_purge(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    text_encoder = CountingTextEncoder()
    image_encoder = CountingImageEncoder()
    with harness(home, encoders=EncoderSet(text_encoder, image_encoder)) as (ctx, main, files):
        image = create_image(
            main,
            files,
            data=image_bytes(color=(220, 40, 40)),
            caption="窗台上的橘猫",
            tags=["室内", "暖光", "治愈"],
        )["asset"]
        video = create_video(
            main,
            files,
            preview_bytes=image_bytes("JPEG", color=(220, 40, 40)),
            caption="窗边日常",
            tags=["日常", "室内", "胶片"],
        )["asset"]
        bgm = create_audio(main, files, "bgm", caption="木吉他背景")["asset"]
        voice = create_audio(main, files, "voice", caption="产品旁白", transcript="这是一段产品旁白的逐字稿内容。")[
            "asset"
        ]
        assert ctx.services.vectors.wait_idle(5.0)
        assert text_encoder.calls == 4
        assert image_encoder.calls == 2

        rows = _embedding_rows(home)
        assert len(rows) == 6
        assert len([row for row in rows if row["modality"] == "text"]) == 4
        image_rows = [row for row in rows if row["modality"] == "image"]
        assert {row["asset_id"] for row in image_rows} == {image["asset_id"], video["asset_id"]}
        assert all(row["dim"] == 16 and row["blob_len"] == 64 for row in rows)
        conn = connect(home / "data" / "library.db")
        try:
            for asset_id in list_asset_ids(conn):
                row = get_asset_row(conn, asset_id)
                assert row is not None
                tags = get_asset_tags(conn, asset_id)
                expected_text = text_hash(text_encoder.model_name, composed_text_for(row, tags))
                stored = conn.execute(
                    "SELECT text_hash FROM asset_embeddings WHERE asset_id=? AND modality='text' AND view='full'",
                    (asset_id,),
                ).fetchone()
                assert stored is not None and stored["text_hash"] == expected_text
        finally:
            conn.close()
        video_stored = next(row for row in image_rows if row["asset_id"] == video["asset_id"])
        assert video_stored is not None
        assert video_stored["text_hash"] == image_source_hash(image_encoder.model_name, video["preview_key"])

        for item, expected_image in (
            (image, "ready"),
            (video, "ready"),
            (bgm, "unavailable"),
            (voice, "unavailable"),
        ):
            fetched = tool_ok(main, "get_asset", {"asset_id": item["asset_id"]})
            assert fetched["vector_status"] == {"text": "ready", "image": expected_image}

        health = main.get("/api/health").json()
        assert health["retrieval"]["coverage"] == {
            "text": {"ready": 4, "total": 4},
            "image": {"ready": 2, "total": 2},
        }
        assert health["retrieval"]["pending_vectors"] == {"text": 0, "image": 0}
        assert health["retrieval"]["failed_vectors"] == {"text": 0, "image": 0}
        assert health["retrieval"]["text_model"]["available"] is True

        reindex = main.post("/api/vector/reindex")
        assert reindex.status_code == 200 and reindex.json()["enqueued"] is True
        assert reindex.json()["notes"] == []
        assert ctx.services.vectors.wait_idle(5.0)
        assert text_encoder.calls == 4 and image_encoder.calls == 2

        updated = main.patch(f"/api/assets/{image['asset_id']}", json={"caption": "海边日落下的橘猫"}).json()
        assert updated["vector_status"] == {"text": "pending", "image": "ready"}
        assert ctx.services.vectors.wait_idle(5.0)
        assert text_encoder.calls == 5 and image_encoder.calls == 2
        ready = tool_ok(main, "get_asset", {"asset_id": image["asset_id"]})
        assert ready["vector_status"] == {"text": "ready", "image": "ready"}

        new_preview = upload_object(files, main, "preview", "image/jpeg", image_bytes("JPEG", color=(40, 60, 220)))
        changed = main.patch(f"/api/assets/{video['asset_id']}", json={"preview_key": new_preview["object_key"]}).json()
        assert changed["vector_status"] == {"text": "ready", "image": "pending"}
        assert not (home / "data" / "objects" / video["preview_key"]).exists()
        assert (home / "data" / "objects" / new_preview["object_key"]).exists()
        assert ctx.services.vectors.wait_idle(5.0)
        assert image_encoder.calls == 3
        visual = tool_ok(main, "search_assets", {"query": "蓝色"})
        assert visual["total"] == 1 and visual["items"][0]["asset_id"] == video["asset_id"]
        assert "visual" in visual["items"][0]["match_reason"]["routes"]

        proxy = upload_object(files, main, "proxy", "video/mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x09" * 40)
        proxy_updated = main.patch(f"/api/assets/{video['asset_id']}", json={"proxy_key": proxy["object_key"]}).json()
        assert proxy_updated["vector_status"] == {"text": "ready", "image": "ready"}
        assert ctx.services.vectors.wait_idle(5.0)
        assert text_encoder.calls == 6 and image_encoder.calls == 3

        tool_ok(main, "archive_asset", {"asset_id": video["asset_id"]})
        archived = tool_ok(main, "search_assets", {"query": "蓝色", "status": "archived"})
        assert archived["total"] == 1
        tool_ok(main, "delete_asset", {"asset_id": video["asset_id"], "confirm_asset_id": video["asset_id"]})
        assert all(row["asset_id"] != video["asset_id"] for row in _embedding_rows(home))
        assert tool_ok(main, "search_assets", {"query": "蓝色"})["total"] == 0
        assert ctx.services.vectors.wait_idle(5.0)
        assert ctx.services.vectors.worker.wait_idle(0.1) is True


def test_worker_failure_status_health_and_restart_recovery(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    failing = FailingTextEncoder()
    with harness(home, encoders=EncoderSet(failing, None)) as (ctx, main, files):
        image = create_image(main, files, caption="窗台上的橘猫", tags=["室内", "暖光", "治愈"])["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        fetched = tool_ok(main, "get_asset", {"asset_id": image["asset_id"]})
        assert fetched["vector_status"] == {"text": "failed", "image": "unavailable"}
        health = main.get("/api/health").json()
        assert health["retrieval"]["failed_vectors"] == {"text": 1, "image": 0}
        assert health["retrieval"]["pending_vectors"] == {"text": 0, "image": 0}
        assert health["retrieval"]["coverage"]["text"] == {"ready": 0, "total": 1}
        result = tool_ok(main, "search_assets", {"query": "窗台"})
        assert result["total"] == 1
        assert "visual: unavailable" in result["notes"] and "vector: unavailable" in result["notes"]
        assert "向量模型当前不可用" in result["hint"]

    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        assert ctx.services.vectors.wait_idle(5.0)
        recovered = tool_ok(main, "get_asset", {"asset_id": image["asset_id"]})
        assert recovered["vector_status"] == {"text": "ready", "image": "ready"}
        health = main.get("/api/health").json()
        assert health["retrieval"]["failed_vectors"] == {"text": 0, "image": 0}
        semantic = tool_ok(main, "search_assets", {"query": "喵星人"})
        assert semantic["total"] == 1 and semantic["notes"] == []


def test_image_decode_failure_marks_failed_and_recovers_after_restore(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    preview = image_bytes("JPEG", color=(220, 40, 40))
    encoders = EncoderSet(FakeTextEncoder(), FakeImageEncoder())
    with harness(home, encoders=encoders, start_worker=False) as (ctx, main, files):
        video = create_video(main, files, preview_bytes=preview, caption="窗台上的橘猫", tags=["室内", "暖光", "治愈"])[
            "asset"
        ]
        preview_path = home / "data" / "objects" / video["preview_key"]
        preview_path.unlink()
        ctx.services.vectors.worker.start()
        assert ctx.services.vectors.wait_idle(5.0)
        fetched = tool_ok(main, "get_asset", {"asset_id": video["asset_id"]})
        assert fetched["vector_status"] == {"text": "ready", "image": "failed"}
        health = main.get("/api/health").json()
        assert health["retrieval"]["failed_vectors"] == {"text": 0, "image": 1}
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        preview_path.write_bytes(preview)

    with harness(home, encoders=encoders) as (ctx, main, files):
        assert ctx.services.vectors.wait_idle(5.0)
        recovered = tool_ok(main, "get_asset", {"asset_id": video["asset_id"]})
        assert recovered["vector_status"] == {"text": "ready", "image": "ready"}
        assert main.get("/api/health").json()["retrieval"]["failed_vectors"] == {"text": 0, "image": 0}


def test_corrupt_vector_returns_storage_error_and_reindex_repairs(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        image = create_image(main, files, caption="窗台上的橘猫", tags=["室内", "暖光", "治愈"])["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        assert tool_ok(main, "search_assets", {"query": "喵星人"})["total"] == 1
        conn = connect(home / "data" / "library.db")
        try:
            conn.execute(
                "UPDATE asset_embeddings SET vec=x'0000' WHERE asset_id=? AND modality='text'",
                (image["asset_id"],),
            )
            conn.commit()
        finally:
            conn.close()
        ctx.services.vectors.invalidate()
        broken = tool_err(main, "search_assets", {"query": "喵星人"})
        assert broken["code"] == "STORAGE_ERROR"
        assert main.post("/api/vector/reindex").status_code == 200
        assert ctx.services.vectors.wait_idle(5.0)
        repaired = tool_ok(main, "search_assets", {"query": "喵星人"})
        assert repaired["total"] == 1 and repaired["notes"] == []
        assert tool_ok(main, "get_asset", {"asset_id": image["asset_id"]})["vector_status"]["text"] == "ready"


def test_partial_models_reindex_and_search_notes(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), None)) as (ctx, main, files):
        image = create_image(main, files, caption="窗台上的橘猫", tags=["室内", "暖光", "治愈"])["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        fetched = tool_ok(main, "get_asset", {"asset_id": image["asset_id"]})
        assert fetched["vector_status"] == {"text": "ready", "image": "unavailable"}
        response = main.post("/api/vector/reindex")
        assert response.status_code == 200 and response.json()["notes"] == ["visual: unavailable"]
        result = tool_ok(main, "search_assets", {"query": "喵星人"})
        assert result["total"] == 1
        assert result["notes"] == ["visual: unavailable"]
        assert "部分语义检索不可用" in result["hint"]
        health = main.get("/api/health").json()
        assert health["retrieval"]["text_model"]["available"] is True
        assert health["retrieval"]["image_model"]["available"] is False

    no_model_home = make_home(tmp_path / "nomodel")
    with harness(no_model_home) as (_ctx, main, files):
        create_image(main, files)
        failed = main.post("/api/vector/reindex")
        assert failed.status_code == 503 and failed.json()["error"]["code"] == "MODEL_UNAVAILABLE"


class BlockingTextEncoder:
    def __init__(self) -> None:
        self.inner = FakeTextEncoder()
        self.model_name = self.inner.model_name
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        self.calls += 1
        self.started.set()
        assert self.release.wait(5.0)
        return self.inner.encode_texts(texts)


def test_worker_stop_skips_queued_assets_and_clears_thread(tmp_path: Path) -> None:
    """回归：stop() 后队列中尚未开始的资产任务不再编码，线程退出后 _thread 置空。"""
    home = make_home(tmp_path)
    encoder = BlockingTextEncoder()
    with harness(home, encoders=EncoderSet(encoder, FakeImageEncoder()), start_worker=False) as (ctx, main, files):
        create_image(main, files, caption="窗台上的橘猫", tags=["室内", "暖光", "治愈"])
        create_image(main, files, image_bytes(color=(20, 200, 20)), caption="绿色草地", tags=["室外", "草地", "自然"])
        create_image(main, files, image_bytes(color=(20, 20, 200)), caption="蓝色大海", tags=["海边", "日落", "晚霞"])
        worker = ctx.services.vectors.worker
        worker.start()
        assert encoder.started.wait(5.0)
        stopper = threading.Thread(target=worker.stop)
        stopper.start()
        encoder.release.set()
        stopper.join(timeout=5.0)
        assert not stopper.is_alive()
        assert worker._thread is None
        assert encoder.calls == 1
