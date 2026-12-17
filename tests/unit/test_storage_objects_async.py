from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.storage.objects import ObjectStore

IMAGE_KEY = "images/2026/01/abcdef012345.png"
VIDEO_KEY = "videos/2026/01/abcdef012345.mp4"


async def _chunks(*items: bytes) -> AsyncIterator[bytes]:
    for item in items:
        yield item


def _expect_code(code: str, func: Any, *args: Any, **kwargs: Any) -> CubbyError:
    with pytest.raises(CubbyError) as excinfo:
        func(*args, **kwargs)
    assert excinfo.value.code == code
    return excinfo.value


def test_write_stream_async_success_and_empty(tmp_path: Path) -> None:
    store = ObjectStore(tmp_path / "objects")
    stored = asyncio.run(store.write_stream_async(IMAGE_KEY, _chunks(b"ab", b"", b"cde")))
    assert stored.object_key == IMAGE_KEY
    assert stored.size_bytes == 5
    assert stored.sha256 == hashlib.sha256(b"abcde").hexdigest()
    assert store.read_bytes(IMAGE_KEY) == b"abcde"
    assert list((tmp_path / "objects").rglob("*.part")) == []

    empty = asyncio.run(store.write_stream_async(VIDEO_KEY, _chunks()))
    assert empty.size_bytes == 0
    assert store.read_bytes(VIDEO_KEY) == b""


def test_write_stream_async_limit_override_and_conflict(tmp_path: Path) -> None:
    root = tmp_path / "objects"
    store = ObjectStore(root, max_bytes=4)
    error = _expect_code(
        "PAYLOAD_TOO_LARGE", lambda: asyncio.run(store.write_stream_async(IMAGE_KEY, _chunks(b"123", b"45")))
    )
    assert error.details == {"max_bytes": 4, "size_bytes": 5}
    assert not store.exists(IMAGE_KEY)
    assert list(root.rglob("*.part")) == []

    override = asyncio.run(store.write_stream_async(VIDEO_KEY, _chunks(b"123456"), max_bytes=10))
    assert override.size_bytes == 6
    _expect_code(
        "INVALID_ARGUMENT", lambda: asyncio.run(store.write_stream_async(IMAGE_KEY, _chunks(b"x"), max_bytes=-1))
    )
    _expect_code("INVALID_ARGUMENT", lambda: asyncio.run(store.write_stream_async("bad", _chunks(b"x"))))

    store.write_bytes(IMAGE_KEY, b"old")
    conflict = _expect_code("CONFLICT", lambda: asyncio.run(store.write_stream_async(IMAGE_KEY, _chunks(b"new"))))
    assert "重新申请" in conflict.hint
    assert store.read_bytes(IMAGE_KEY) == b"old"
    assert list(root.rglob("*.part")) == []


def test_write_stream_async_cleans_part_on_chunk_error_and_cancel(tmp_path: Path) -> None:
    root = tmp_path / "objects"
    store = ObjectStore(root)

    async def broken() -> AsyncIterator[bytes]:
        yield b"partial"
        raise CubbyError("UNAUTHORIZED", "token expired")

    with pytest.raises(CubbyError) as excinfo:
        asyncio.run(store.write_stream_async(IMAGE_KEY, broken()))
    assert excinfo.value.code == "UNAUTHORIZED"
    assert not store.exists(IMAGE_KEY)
    assert list(root.rglob("*.part")) == []

    async def cancelled() -> AsyncIterator[bytes]:
        yield b"partial"
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(store.write_stream_async(IMAGE_KEY, cancelled()))
    assert not store.exists(IMAGE_KEY)
    assert list(root.rglob("*.part")) == []


def test_write_stream_async_maps_io_errors_and_cleans(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("file", encoding="utf-8")
    bad_store = ObjectStore(blocker)
    _expect_code("STORAGE_ERROR", lambda: asyncio.run(bad_store.write_stream_async(IMAGE_KEY, _chunks(b"x"))))

    root = tmp_path / "objects"
    store = ObjectStore(root)

    class FailingHandle:
        def write(self, data: bytes) -> int:
            raise OSError("disk full")

        def flush(self) -> None:
            return None

        def close(self) -> None:
            return None

    original_open = Path.open

    def fake_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if self.name.endswith(".part"):
            return FailingHandle()
        return original_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fake_open)
    _expect_code("STORAGE_ERROR", lambda: asyncio.run(store.write_stream_async(IMAGE_KEY, _chunks(b"x"))))
    assert list(root.rglob("*.part")) == []
    monkeypatch.setattr(Path, "open", original_open)
