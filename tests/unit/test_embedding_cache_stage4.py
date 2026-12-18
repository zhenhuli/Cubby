"""阶段 4 单元测试：向量缓存矩阵、过滤与损坏检测。"""

from __future__ import annotations

import struct
import threading
from typing import Any

import numpy as np
import pytest

from cubby_library.embedding import cache as cache_mod
from cubby_library.embedding.cache import LoadedVectors, VectorCache
from cubby_library.errors import CubbyError
from cubby_library.storage.embeddings import StoredVector


def _blob(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}f", *values)


def _stored(asset_id: str, dim: int, values: list[float]) -> StoredVector:
    return StoredVector(
        asset_id=asset_id,
        modality="text",
        model="m",
        dim=dim,
        blob=_blob(values),
        text_hash="h",
        updated_at="2026-12-17T00:00:00Z",
    )


def _loaded() -> LoadedVectors:
    matrix = np.asarray([[1.0, 0.0], [0.8, 0.2], [-1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    return LoadedVectors(["as_a", "as_b", "as_c", "as_d"], matrix)


def test_loaded_vectors_top_k_filters_and_limits() -> None:
    loaded = _loaded()
    assert len(loaded) == 4
    empty = LoadedVectors([], np.zeros((0, 0), dtype=np.float32))
    assert len(empty) == 0 and empty.top_k(np.ones(2, dtype=np.float32), None, 5) == []
    query = np.asarray([1.0, 1.0], dtype=np.float32)
    assert [item[0] for item in loaded.top_k(query, None, 10)] == ["as_a", "as_b", "as_d"]
    assert [item[0] for item in loaded.top_k(query, None, 2)] == ["as_a", "as_b"]
    assert [item[0] for item in loaded.top_k(query, {"as_d", "as_b"}, 5)] == ["as_b", "as_d"]
    assert loaded.top_k(query, {"as_missing"}, 5) == []
    assert [item[0] for item in loaded.top_k(query, None, 5, positive_only=False)] == [
        "as_a",
        "as_b",
        "as_d",
        "as_c",
    ]
    zero_query = np.asarray([1.0, 0.0], dtype=np.float32)
    assert [item[0] for item in loaded.top_k(zero_query, None, 10)] == ["as_a", "as_b"]
    with pytest.raises(CubbyError) as mismatch:
        loaded.top_k(np.ones(3, dtype=np.float32), None, 5)
    assert mismatch.value.code == "STORAGE_ERROR"


def test_cache_load_and_invalidations(monkeypatch: pytest.MonkeyPatch) -> None:
    cache = VectorCache()
    monkeypatch.setattr(
        cache_mod,
        "load_model_vectors",
        lambda conn, modality, model: [],
    )
    loaded = cache.load(None, "text", "m")  # type: ignore[arg-type]
    assert len(loaded) == 0
    monkeypatch.setattr(
        cache_mod,
        "load_model_vectors",
        lambda conn, modality, model: [_stored("as_a", 2, [1.0, 0.0])],
    )
    cache.invalidate("image")  # 不影响 text 键（空结果仍缓存）
    assert cache.load(None, "text", "m").ids == ()  # type: ignore[arg-type]
    cache.invalidate("text")
    assert cache.load(None, "text", "m").ids == ("as_a",)  # type: ignore[arg-type]
    monkeypatch.setattr(
        cache_mod,
        "load_model_vectors",
        lambda conn, modality, model: [_stored("as_b", 2, [0.0, 1.0])],
    )
    assert cache.load(None, "text", "m").ids == ("as_a",)  # type: ignore[arg-type]
    cache.invalidate()
    assert cache.load(None, "text", "m").ids == ("as_b",)  # type: ignore[arg-type]


def test_cache_load_drops_stale_snapshot_after_invalidate(monkeypatch: pytest.MonkeyPatch) -> None:
    cache = VectorCache()
    started = threading.Event()
    release = threading.Event()
    calls = {"count": 0}

    def loader(conn: object, modality: str, model: str) -> list[StoredVector]:
        calls["count"] += 1
        if calls["count"] == 1:
            started.set()
            assert release.wait(5)
            return [_stored("as_a", 2, [1.0, 0.0])]
        return [_stored("as_b", 2, [0.0, 1.0])]

    monkeypatch.setattr(cache_mod, "load_model_vectors", loader)
    result: dict[str, tuple[str, ...]] = {}

    def run() -> None:
        result["ids"] = cache.load(None, "text", "m").ids  # type: ignore[arg-type]

    thread = threading.Thread(target=run)
    thread.start()
    assert started.wait(5)
    cache.invalidate("text")
    release.set()
    thread.join(5)
    assert result["ids"] == ("as_a",)
    assert cache.load(None, "text", "m").ids == ("as_b",)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("stored", "message"),
    [
        ([_stored("as_a", 2, [1.0, float("nan")])], "非法数值"),
        ([_stored("as_a", 0, [])], "损坏"),
        ([_stored("as_diff", 2, [1.0, 0.0]), _stored("as_dim", 3, [1.0, 0.0, 0.0])], "维度"),
    ],
)
def test_cache_load_corruption_detection(monkeypatch: pytest.MonkeyPatch, stored: Any, message: str) -> None:
    cache = VectorCache()
    monkeypatch.setattr(cache_mod, "load_model_vectors", lambda conn, modality, model: stored)
    with pytest.raises(CubbyError) as error:
        cache.load(None, "text", "m")  # type: ignore[arg-type]
    assert error.value.code == "STORAGE_ERROR"
    assert message in error.value.message
