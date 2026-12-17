from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, BinaryIO

import pytest

from cubby_library.errors import CubbyError
from cubby_library.storage.objects import ObjectStore

IMAGE_KEY = "images/2026/01/abcdef012345.png"
VIDEO_KEY = "videos/2026/01/abcdef012345.mp4"
AUDIO_KEY = "audios/2026/01/abcdef012345.mp3"
MISSING_KEY = "images/2026/01/ffffffffffff.png"


def _expect_code(code: str, func: Any, *args: Any, **kwargs: Any) -> CubbyError:
    with pytest.raises(CubbyError) as excinfo:
        func(*args, **kwargs)
    assert excinfo.value.code == code
    return excinfo.value


def test_store_init_and_path(tmp_path: Path) -> None:
    store = ObjectStore(tmp_path / "objects", max_bytes=1024)
    assert store.root == tmp_path / "objects"
    assert store.max_bytes == 1024
    assert store.path_for(IMAGE_KEY) == (tmp_path / "objects" / IMAGE_KEY).resolve()
    _expect_code("INVALID_ARGUMENT", ObjectStore, tmp_path / "objects", max_bytes=-1)


def test_write_bytes_and_read(tmp_path: Path) -> None:
    root = tmp_path / "objects"
    store = ObjectStore(root)
    data = b"hello world"
    stored = store.write_bytes(IMAGE_KEY, data)
    assert stored.object_key == IMAGE_KEY
    assert stored.size_bytes == len(data)
    assert stored.sha256 == hashlib.sha256(data).hexdigest()
    assert store.exists(IMAGE_KEY) is True
    assert store.size_bytes(IMAGE_KEY) == len(data)
    assert store.read_bytes(IMAGE_KEY) == data
    assert store.sha256(IMAGE_KEY) == hashlib.sha256(data).hexdigest()
    assert (root / IMAGE_KEY).is_file()
    assert list(root.rglob("*.part")) == []


def test_write_stream_multiple_chunks_and_empty(tmp_path: Path) -> None:
    store = ObjectStore(tmp_path / "objects")
    stored = store.write_stream(VIDEO_KEY, iter([b"ab", b"", b"cde"]))
    assert stored.size_bytes == 5
    assert stored.sha256 == hashlib.sha256(b"abcde").hexdigest()
    assert store.read_bytes(VIDEO_KEY) == b"abcde"

    empty = store.write_stream(AUDIO_KEY, [])
    assert empty.size_bytes == 0
    assert empty.sha256 == hashlib.sha256(b"").hexdigest()
    assert store.read_bytes(AUDIO_KEY) == b""


def test_max_bytes_limit_and_override(tmp_path: Path) -> None:
    root = tmp_path / "objects"
    store = ObjectStore(root, max_bytes=4)
    error = _expect_code("PAYLOAD_TOO_LARGE", store.write_bytes, IMAGE_KEY, b"12345")
    assert error.details == {"max_bytes": 4, "size_bytes": 5}
    assert not store.exists(IMAGE_KEY)
    assert list(root.rglob("*.part")) == []

    boundary = store.write_bytes(IMAGE_KEY, b"1234")
    assert boundary.size_bytes == 4

    override = store.write_bytes(VIDEO_KEY, b"123456", max_bytes=10)
    assert override.size_bytes == 6
    _expect_code("INVALID_ARGUMENT", store.write_bytes, AUDIO_KEY, b"x", max_bytes=-1)


def test_write_existing_object_conflicts(tmp_path: Path) -> None:
    store = ObjectStore(tmp_path / "objects")
    store.write_bytes(IMAGE_KEY, b"old")
    _expect_code("CONFLICT", store.write_bytes, IMAGE_KEY, b"new")
    assert store.read_bytes(IMAGE_KEY) == b"old"
    assert list((tmp_path / "objects").rglob("*.part")) == []


def test_missing_and_invalid_keys(tmp_path: Path) -> None:
    store = ObjectStore(tmp_path / "objects")
    assert store.exists(MISSING_KEY) is False
    assert store.delete(MISSING_KEY) is False
    _expect_code("NOT_FOUND", store.read_bytes, MISSING_KEY)
    _expect_code("NOT_FOUND", store.sha256, MISSING_KEY)
    _expect_code("NOT_FOUND", store.size_bytes, MISSING_KEY)
    _expect_code("NOT_FOUND", lambda: list(store.iter_chunks(MISSING_KEY)))

    _expect_code("INVALID_ARGUMENT", store.write_bytes, "bad", b"x")
    _expect_code("INVALID_ARGUMENT", store.read_bytes, "bad")
    _expect_code("INVALID_ARGUMENT", store.exists, "bad")
    _expect_code("INVALID_ARGUMENT", store.size_bytes, "bad")
    _expect_code("INVALID_ARGUMENT", store.delete, "bad")
    store.write_bytes(IMAGE_KEY, b"abcdef")
    _expect_code("INVALID_ARGUMENT", lambda: list(store.iter_chunks(IMAGE_KEY, chunk_size=0)))


def test_iter_chunks_and_delete(tmp_path: Path) -> None:
    store = ObjectStore(tmp_path / "objects")
    store.write_bytes(VIDEO_KEY, b"abcdefg")
    assert list(store.iter_chunks(VIDEO_KEY, chunk_size=3)) == [b"abc", b"def", b"g"]
    assert store.delete(VIDEO_KEY) is True
    assert store.exists(VIDEO_KEY) is False
    assert store.delete(VIDEO_KEY) is False


def test_write_stream_generator_failure_cleans_part(tmp_path: Path) -> None:
    store = ObjectStore(tmp_path / "objects")

    def broken_chunks() -> Any:
        yield b"partial"
        raise RuntimeError("source stream broke")

    _expect_code("STORAGE_ERROR", store.write_stream, IMAGE_KEY, broken_chunks())
    assert not store.exists(IMAGE_KEY)
    assert list((tmp_path / "objects").rglob("*.part")) == []


def test_write_errors_map_to_storage_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("file", encoding="utf-8")
    bad_store = ObjectStore(blocker)
    _expect_code("STORAGE_ERROR", bad_store.write_bytes, IMAGE_KEY, b"x")

    store = ObjectStore(tmp_path / "objects")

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
    _expect_code("STORAGE_ERROR", store.write_bytes, IMAGE_KEY, b"x")
    assert list((tmp_path / "objects").rglob("*.part")) == []


def test_read_errors_map_to_storage_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = ObjectStore(tmp_path / "objects")
    store.write_bytes(IMAGE_KEY, b"data")
    original_read_bytes = Path.read_bytes

    def fake_read_bytes(self: Path) -> bytes:
        raise OSError("read failed")

    monkeypatch.setattr(Path, "read_bytes", fake_read_bytes)
    _expect_code("STORAGE_ERROR", store.read_bytes, IMAGE_KEY)
    monkeypatch.setattr(Path, "read_bytes", original_read_bytes)

    class FakePath:
        name = "abcdef012345.png"

        def stat(self) -> Any:
            raise OSError("stat failed")

        def read_bytes(self) -> bytes:
            raise OSError("read failed")

        def open(self, mode: str = "r", *args: Any, **kwargs: Any) -> BinaryIO:
            raise OSError("open failed")

        def is_file(self) -> bool:
            return True

        def unlink(self) -> None:
            raise OSError("unlink failed")

    fake_path = FakePath()
    monkeypatch.setattr(store, "_require_file", lambda key: fake_path)
    _expect_code("STORAGE_ERROR", store.size_bytes, IMAGE_KEY)
    _expect_code("STORAGE_ERROR", lambda: list(store.iter_chunks(IMAGE_KEY)))
    monkeypatch.setattr(store, "path_for", lambda key: fake_path)
    _expect_code("STORAGE_ERROR", store.delete, IMAGE_KEY)
