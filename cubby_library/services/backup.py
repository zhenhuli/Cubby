"""DB + objects 一致性备份与恢复（docs/04 §3、docs/install.md）。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import zipfile
import zlib
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

from cubby_library.errors import CubbyError
from cubby_library.runtime import ensure_home
from cubby_library.storage.backup import DatabaseSnapshot, inspect_database, snapshot_database
from cubby_library.storage.backup_manifest import (
    BACKUP_FORMAT,
    BACKUP_FORMAT_VERSION,
    DB_NAME,
    MANIFEST_NAME,
    OBJECT_PREFIX,
    Manifest,
    ManifestEntry,
    invalid_archive,
    load_manifest,
)
from cubby_library.storage.db import SCHEMA_VERSION, utc_now_iso
from cubby_library.storage.object_keys import object_path

_READ_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class BackupResult:
    """一次备份的结果摘要。"""

    archive: Path
    created_at: str
    schema_version: int
    asset_count: int
    object_count: int
    size_bytes: int


@dataclass(frozen=True)
class RestoreResult:
    """一次恢复的结果摘要。"""

    home: Path
    archive: Path
    created_at: str
    schema_version: int
    asset_count: int
    object_count: int


def _utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def _resolve_archive(home: Path, output: Path | None) -> Path:
    if output is None:
        return (home / "data" / "backups" / f"cubby-backup-{_utc_stamp()}.zip").resolve()
    path = output.expanduser().resolve()
    if path.exists() and path.is_dir():
        raise CubbyError("INVALID_ARGUMENT", "备份文件路径不能是文件夹", hint="请指定一个 .zip 文件路径")
    return path


def _stream_to(src: IO[bytes], dst: IO[bytes], *, limit: int | None) -> tuple[int, str]:
    digest = hashlib.sha256()
    total = 0
    for chunk in iter(lambda: src.read(_READ_CHUNK), b""):
        total += len(chunk)
        if limit is not None and total > limit:
            raise invalid_archive("归档条目大小超出清单")
        digest.update(chunk)
        dst.write(chunk)
    return total, digest.hexdigest()


def _write_file_entry(zf: zipfile.ZipFile, source: Path, arcname: str, compress_type: int) -> ManifestEntry:
    info = zipfile.ZipInfo(arcname)
    info.compress_type = compress_type
    info.date_time = (1980, 1, 1, 0, 0, 0)
    info.external_attr = 0o600 << 16
    try:
        with source.open("rb") as src, zf.open(info, "w", force_zip64=True) as dst:
            total, digest = _stream_to(src, dst, limit=None)
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "读取备份源文件失败", hint="检查文件权限与磁盘状态") from exc
    return ManifestEntry(path=arcname, size_bytes=total, sha256=digest)


def _require_object(objects_root: Path, key: str) -> Path:
    path = object_path(objects_root, key)
    if not path.is_file():
        raise CubbyError(
            "STORAGE_ERROR",
            "备份失败：数据库引用的对象文件缺失",
            hint="停止写入后重试；若对象文件已丢失，请先修复数据再备份",
            details={"object_key": key},
        )
    return path


def _write_archive(part: Path, db_file: Path, objects_root: Path, snapshot: DatabaseSnapshot, created_at: str) -> None:
    files: list[ManifestEntry] = []
    with zipfile.ZipFile(part, "w") as zf:
        files.append(_write_file_entry(zf, db_file, DB_NAME, zipfile.ZIP_DEFLATED))
        for key in snapshot.object_keys:
            entry = _write_file_entry(
                zf, _require_object(objects_root, key), f"{OBJECT_PREFIX}{key}", zipfile.ZIP_STORED
            )
            files.append(entry)
        manifest = {
            "format": BACKUP_FORMAT,
            "format_version": BACKUP_FORMAT_VERSION,
            "created_at": created_at,
            "schema_version": snapshot.schema_version,
            "asset_count": snapshot.asset_count,
            "object_count": len(snapshot.object_keys),
            "files": [entry.to_dict() for entry in files],
        }
        payload = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)
        zf.writestr(MANIFEST_NAME, payload, compress_type=zipfile.ZIP_DEFLATED)


def create_backup(home: Path, output: Path | None = None) -> BackupResult:
    """创建一致性备份：先快照数据库，再复制快照中引用的全部对象到 zip。"""
    home = home.expanduser().resolve()
    archive = _resolve_archive(home, output)
    if archive.exists():
        raise CubbyError("CONFLICT", "备份文件已存在", hint="换一个输出路径，避免覆盖已有备份")
    try:
        archive.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".cubby-backup-", dir=str(archive.parent)))
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "无法创建备份临时目录", hint="检查备份目录权限与磁盘空间") from exc
    part = archive.with_name(f".{archive.name}.{os.getpid()}.part")
    created_at = utc_now_iso()
    try:
        snapshot = snapshot_database(home / "data" / DB_NAME, staging / DB_NAME)
        _write_archive(part, staging / DB_NAME, home / "data" / "objects", snapshot, created_at)
        os.replace(part, archive)
        size_bytes = archive.stat().st_size
    except CubbyError:
        with suppress(OSError):
            part.unlink()
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        with suppress(OSError):
            part.unlink()
        raise CubbyError("STORAGE_ERROR", "备份归档写入失败", hint="检查备份目录权限与磁盘空间") from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return BackupResult(
        archive=archive,
        created_at=created_at,
        schema_version=snapshot.schema_version,
        asset_count=snapshot.asset_count,
        object_count=len(snapshot.object_keys),
        size_bytes=size_bytes,
    )


def _validate_archive_entries(zf: zipfile.ZipFile, manifest: Manifest) -> None:
    actual: set[str] = set()
    for info in zf.infolist():
        if info.filename == MANIFEST_NAME:
            continue
        if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
            raise invalid_archive("归档包含目录或符号链接")
        actual.add(info.filename)
    if actual != set(manifest.files):
        raise invalid_archive("归档条目与清单不一致")


def _copy_zip_entry(zf: zipfile.ZipFile, entry: ManifestEntry, target: Path) -> None:
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(entry.path) as src, target.open("wb") as dst:
            total, digest = _stream_to(src, dst, limit=entry.size_bytes)
    except CubbyError:
        raise
    except (OSError, EOFError, RuntimeError, zipfile.BadZipFile, zlib.error) as exc:
        raise invalid_archive("归档条目无法读取") from exc
    if total != entry.size_bytes or digest != entry.sha256:
        raise invalid_archive("归档条目内容与清单不一致")


def _extract_and_verify(zf: zipfile.ZipFile, manifest: Manifest, staging: Path) -> DatabaseSnapshot:
    objects_root = staging / "objects"
    try:
        objects_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "无法创建恢复临时目录", hint="检查目标目录权限与磁盘空间") from exc
    for entry in manifest.files.values():
        if entry.path == DB_NAME:
            target = staging / DB_NAME
        else:
            target = object_path(objects_root, entry.path[len(OBJECT_PREFIX) :])
        _copy_zip_entry(zf, entry, target)
    snapshot = inspect_database(staging / DB_NAME)
    if snapshot.schema_version > SCHEMA_VERSION:
        raise CubbyError("STORAGE_ERROR", "备份数据库版本高于当前程序支持", hint="升级 Cubby 后再恢复该备份")
    if snapshot.schema_version < 1:
        raise invalid_archive("备份数据库未初始化")
    if snapshot.schema_version != manifest.schema_version:
        raise invalid_archive("数据库版本与清单不一致")
    if snapshot.asset_count != manifest.asset_count:
        raise invalid_archive("资产数量与清单不一致")
    if frozenset(snapshot.object_keys) != manifest.object_keys:
        raise invalid_archive("对象清单与数据库引用不一致")
    return snapshot


def _ensure_restore_target(home: Path) -> None:
    if home.exists() and not home.is_dir():
        raise CubbyError("CONFLICT", "恢复目标不是文件夹", hint="请指定一个空数据目录")
    db_path = home / "data" / DB_NAME
    objects = home / "data" / "objects"
    hint = "请恢复到一个空数据目录，再执行 cubby home set <目录>"
    if db_path.exists():
        raise CubbyError("CONFLICT", "目标数据目录已有数据库", hint=hint)
    if objects.exists():
        try:
            has_objects = not objects.is_dir() or next(objects.iterdir(), None) is not None
        except OSError as exc:
            raise CubbyError("STORAGE_ERROR", "无法检查恢复目标目录", hint="检查目录权限") from exc
        if has_objects:
            raise CubbyError("CONFLICT", "目标数据目录已有素材对象", hint=hint)


def _commit_restore(home: Path, staging: Path) -> None:
    ensure_home(home)
    data_dir = home / "data"
    objects_target = data_dir / "objects"
    db_target = data_dir / DB_NAME
    try:
        if objects_target.exists():
            objects_target.rmdir()
        os.replace(staging / DB_NAME, db_target)
        try:
            os.replace(staging / "objects", objects_target)
        except OSError as exc:
            with suppress(OSError):
                db_target.unlink()
            raise CubbyError("STORAGE_ERROR", "恢复写入失败", hint="检查目标目录权限与磁盘空间后重试") from exc
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "恢复写入失败", hint="检查目标目录权限与磁盘空间后重试") from exc


def restore_backup(archive: Path, home: Path) -> RestoreResult:
    """校验备份归档并恢复到空数据目录；不覆盖已有数据库或对象。"""
    archive = archive.expanduser().resolve()
    home = home.expanduser().resolve()
    if not archive.is_file():
        raise CubbyError("NOT_FOUND", "备份文件不存在", hint="检查备份文件路径")
    _ensure_restore_target(home)
    try:
        home.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".cubby-restore-", dir=str(home.parent)))
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "无法创建恢复临时目录", hint="检查目标目录权限与磁盘空间") from exc
    try:
        try:
            with zipfile.ZipFile(archive) as zf:
                manifest = load_manifest(zf)
                _validate_archive_entries(zf, manifest)
                snapshot = _extract_and_verify(zf, manifest, staging)
        except CubbyError:
            raise
        except (OSError, EOFError, RuntimeError, zipfile.BadZipFile, zlib.error) as exc:
            raise invalid_archive("备份文件损坏或不是合法归档") from exc
        _commit_restore(home, staging)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return RestoreResult(
        home=home,
        archive=archive,
        created_at=manifest.created_at,
        schema_version=snapshot.schema_version,
        asset_count=snapshot.asset_count,
        object_count=len(snapshot.object_keys),
    )
