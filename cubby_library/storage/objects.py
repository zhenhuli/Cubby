"""对象存储：原子写入、大小限制、哈希与安全读写（docs/03 §1、docs/04 §1.1）。"""

from __future__ import annotations

import hashlib
import os
from collections.abc import AsyncIterable, Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from cubby_library.errors import CubbyError
from cubby_library.storage.object_keys import object_path, validate_object_key

_READ_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class StoredObject:
    object_key: str
    size_bytes: int
    sha256: str


def _storage_error(message: str) -> CubbyError:
    return CubbyError("STORAGE_ERROR", message, hint="检查 data/objects 目录权限与磁盘空间")


def _cleanup_part(part: Path) -> None:
    with suppress(OSError):
        part.unlink()


def _open_part(part: Path) -> BinaryIO:
    try:
        return part.open("wb")
    except OSError as exc:
        raise _storage_error("对象写入失败") from exc


def _ensure_within_limit(total: int, limit: int | None) -> int:
    if limit is not None and total > limit:
        raise CubbyError(
            "PAYLOAD_TOO_LARGE",
            "上传内容超过大小上限",
            hint="缩小文件或调整上传上限后重新申请上传",
            details={"max_bytes": limit, "size_bytes": total},
        )
    return total


def _resolve_limit(default_limit: int | None, max_bytes: int | None) -> int | None:
    limit = default_limit if max_bytes is None else max_bytes
    if limit is not None and limit < 0:
        raise CubbyError("INVALID_ARGUMENT", "max_bytes 不能为负数")
    return limit


def _write_part(part: Path, chunks: Iterable[bytes], limit: int | None) -> tuple[int, str]:
    digest = hashlib.sha256()
    total = 0
    handle = _open_part(part)
    try:
        for chunk in chunks:
            data = bytes(chunk)
            total = _ensure_within_limit(total + len(data), limit)
            handle.write(data)
            digest.update(data)
        handle.flush()
    except OSError as exc:
        raise _storage_error("对象写入失败") from exc
    finally:
        with suppress(OSError):
            handle.close()
    return total, digest.hexdigest()


async def _write_part_async(part: Path, chunks: AsyncIterable[bytes], limit: int | None) -> tuple[int, str]:
    digest = hashlib.sha256()
    total = 0
    handle = _open_part(part)
    try:
        async for chunk in chunks:
            data = bytes(chunk)
            total = _ensure_within_limit(total + len(data), limit)
            handle.write(data)
            digest.update(data)
        handle.flush()
    except OSError as exc:
        raise _storage_error("对象写入失败") from exc
    finally:
        with suppress(OSError):
            handle.close()
    return total, digest.hexdigest()


class ObjectStore:
    """data/objects 下的对象读写；所有 key 先经规则校验再解析真实路径。"""

    def __init__(self, objects_root: Path, *, max_bytes: int | None = None) -> None:
        if max_bytes is not None and max_bytes < 0:
            raise CubbyError("INVALID_ARGUMENT", "max_bytes 不能为负数")
        self.root = objects_root
        self.max_bytes = max_bytes

    def path_for(self, object_key: str) -> Path:
        return object_path(self.root, object_key)

    def exists(self, object_key: str) -> bool:
        return self.path_for(object_key).is_file()

    def _require_file(self, object_key: str) -> Path:
        path = self.path_for(object_key)
        if not path.is_file():
            raise CubbyError("NOT_FOUND", "对象不存在", details={"object_key": object_key})
        return path

    def size_bytes(self, object_key: str) -> int:
        path = self._require_file(object_key)
        try:
            return path.stat().st_size
        except OSError as exc:
            raise _storage_error("读取对象大小失败") from exc

    def write_stream(
        self,
        object_key: str,
        chunks: Iterable[bytes],
        *,
        max_bytes: int | None = None,
    ) -> StoredObject:
        key = validate_object_key(object_key)
        limit = _resolve_limit(self.max_bytes, max_bytes)
        path = self.path_for(key)
        part = path.with_name(f"{path.name}.part")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            total, digest = _write_part(part, chunks, limit)
            if path.exists():
                raise CubbyError("CONFLICT", "对象已存在", hint="重新申请上传地址")
            os.replace(part, path)
        except CubbyError:
            _cleanup_part(part)
            raise
        except OSError as exc:
            _cleanup_part(part)
            raise _storage_error("对象写入失败") from exc
        except Exception as exc:
            _cleanup_part(part)
            raise _storage_error("对象写入失败") from exc
        return StoredObject(object_key=key, size_bytes=total, sha256=digest)

    async def write_stream_async(
        self,
        object_key: str,
        chunks: AsyncIterable[bytes],
        *,
        max_bytes: int | None = None,
    ) -> StoredObject:
        """异步流式写入：与同步版本同样先落 `.part`，失败/取消时清理半成品。"""
        key = validate_object_key(object_key)
        limit = _resolve_limit(self.max_bytes, max_bytes)
        path = self.path_for(key)
        part = path.with_name(f"{path.name}.part")
        total = 0
        digest = ""
        renamed = False
        try:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise _storage_error("对象写入失败") from exc
            total, digest = await _write_part_async(part, chunks, limit)
            if path.exists():
                raise CubbyError("CONFLICT", "对象已存在", hint="重新申请上传地址")
            os.replace(part, path)
            renamed = True
        except CubbyError:
            raise
        except OSError as exc:
            raise _storage_error("对象写入失败") from exc
        finally:
            if not renamed:
                _cleanup_part(part)
        return StoredObject(object_key=key, size_bytes=total, sha256=digest)

    def write_bytes(self, object_key: str, data: bytes, *, max_bytes: int | None = None) -> StoredObject:
        return self.write_stream(object_key, [data], max_bytes=max_bytes)

    def read_bytes(self, object_key: str) -> bytes:
        path = self._require_file(object_key)
        try:
            return path.read_bytes()
        except OSError as exc:
            raise _storage_error("对象读取失败") from exc

    def iter_chunks(self, object_key: str, *, chunk_size: int = _READ_CHUNK_SIZE) -> Iterator[bytes]:
        if chunk_size <= 0:
            raise CubbyError("INVALID_ARGUMENT", "chunk_size 必须为正整数")
        path = self._require_file(object_key)
        try:
            with path.open("rb") as handle:
                yield from iter(lambda: handle.read(chunk_size), b"")
        except OSError as exc:
            raise _storage_error("对象读取失败") from exc

    def sha256(self, object_key: str) -> str:
        digest = hashlib.sha256()
        for chunk in self.iter_chunks(object_key):
            digest.update(chunk)
        return digest.hexdigest()

    def delete(self, object_key: str) -> bool:
        path = self.path_for(object_key)
        try:
            if not path.is_file():
                return False
            path.unlink()
            return True
        except OSError as exc:
            raise _storage_error("对象删除失败") from exc
