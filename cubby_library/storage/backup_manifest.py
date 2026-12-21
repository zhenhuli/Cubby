"""备份归档 manifest 的解析与校验（docs/04 §3）。"""

from __future__ import annotations

import json
import re
import zipfile
import zlib
from dataclasses import dataclass
from typing import Any, TypeGuard

from cubby_library.errors import CubbyError
from cubby_library.storage.object_keys import validate_object_key

BACKUP_FORMAT = "cubby-backup"
BACKUP_FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"
DB_NAME = "library.db"
OBJECT_PREFIX = "objects/"
_MAX_MANIFEST_BYTES = 5 * 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ManifestEntry:
    path: str
    size_bytes: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "size_bytes": self.size_bytes, "sha256": self.sha256}


@dataclass(frozen=True)
class Manifest:
    created_at: str
    schema_version: int
    asset_count: int
    object_count: int
    files: dict[str, ManifestEntry]
    object_keys: frozenset[str]


def invalid_archive(reason: str, hint: str = "请使用本工具生成且未损坏的备份文件") -> CubbyError:
    return CubbyError("INVALID_ARGUMENT", f"备份文件非法：{reason}", hint=hint)


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_entry(raw: object) -> ManifestEntry:
    if not isinstance(raw, dict):
        raise invalid_archive("manifest.json 的 files 条目必须是对象")
    path = raw.get("path")
    size = raw.get("size_bytes")
    sha = raw.get("sha256")
    if not isinstance(path, str) or not path or "\\" in path or path.startswith("/"):
        raise invalid_archive("manifest.json 包含非法路径")
    if any(part in {"", ".", ".."} for part in path.split("/")):
        raise invalid_archive("manifest.json 包含非法路径")
    if not _is_int(size) or size < 0:
        raise invalid_archive("manifest.json 的 size_bytes 非法")
    if not isinstance(sha, str) or _SHA256_RE.fullmatch(sha) is None:
        raise invalid_archive("manifest.json 的 sha256 非法")
    return ManifestEntry(path=path, size_bytes=size, sha256=sha)


def _parse_scalars(data: dict[str, Any]) -> tuple[str, int, int, int]:
    if data.get("format") != BACKUP_FORMAT or data.get("format_version") != BACKUP_FORMAT_VERSION:
        raise invalid_archive("不支持的备份格式或版本")
    created_at = data.get("created_at")
    schema_version = data.get("schema_version")
    asset_count = data.get("asset_count")
    object_count = data.get("object_count")
    if not isinstance(created_at, str) or not created_at.strip():
        raise invalid_archive("manifest.json 缺少 created_at")
    if not _is_int(schema_version) or schema_version < 1:
        raise invalid_archive("manifest.json 的 schema_version 非法")
    if not _is_int(asset_count) or asset_count < 0 or not _is_int(object_count) or object_count < 0:
        raise invalid_archive("manifest.json 的资产或对象数量非法")
    return created_at, schema_version, asset_count, object_count


def _parse_files(files_raw: object) -> dict[str, ManifestEntry]:
    if not isinstance(files_raw, list) or not files_raw:
        raise invalid_archive("manifest.json 缺少 files 清单")
    files: dict[str, ManifestEntry] = {}
    for item in files_raw:
        entry = _parse_entry(item)
        if entry.path in files:
            raise invalid_archive("manifest.json 包含重复文件")
        files[entry.path] = entry
    if DB_NAME not in files:
        raise invalid_archive("备份缺少 library.db")
    return files


def _parse_object_keys(files: dict[str, ManifestEntry]) -> frozenset[str]:
    keys: set[str] = set()
    for path in files:
        if path == DB_NAME:
            continue
        if not path.startswith(OBJECT_PREFIX):
            raise invalid_archive("备份包含未知路径")
        key = path[len(OBJECT_PREFIX) :]
        try:
            validate_object_key(key)
        except CubbyError as exc:
            raise invalid_archive("备份包含非法对象 key") from exc
        keys.add(key)
    return frozenset(keys)


def _parse_manifest(data: object) -> Manifest:
    if not isinstance(data, dict):
        raise invalid_archive("manifest.json 顶层必须是对象")
    created_at, schema_version, asset_count, object_count = _parse_scalars(data)
    files = _parse_files(data.get("files"))
    object_keys = _parse_object_keys(files)
    if len(object_keys) != object_count:
        raise invalid_archive("对象数量与清单不一致")
    return Manifest(
        created_at=created_at,
        schema_version=schema_version,
        asset_count=asset_count,
        object_count=object_count,
        files=files,
        object_keys=object_keys,
    )


def load_manifest(zf: zipfile.ZipFile) -> Manifest:
    """从备份 zip 读取并校验 manifest.json；不信任归档内的任何未校验数据。"""
    names = zf.namelist()
    if len(names) != len(set(names)):
        raise invalid_archive("归档包含重复条目")
    try:
        info = zf.getinfo(MANIFEST_NAME)
    except KeyError as exc:
        raise invalid_archive("缺少 manifest.json") from exc
    if info.file_size > _MAX_MANIFEST_BYTES:
        raise invalid_archive("manifest.json 过大")
    try:
        with zf.open(info) as handle:
            raw = handle.read(_MAX_MANIFEST_BYTES + 1)
    except (OSError, EOFError, RuntimeError, zipfile.BadZipFile, zlib.error) as exc:
        raise invalid_archive("manifest.json 无法读取") from exc
    if len(raw) > _MAX_MANIFEST_BYTES:
        raise invalid_archive("manifest.json 过大")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise invalid_archive("manifest.json 不是合法 JSON") from exc
    return _parse_manifest(data)
