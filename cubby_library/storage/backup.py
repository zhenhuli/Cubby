"""备份用数据库快照与对象引用读取（docs/04 §3、docs/install.md）。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from cubby_library.errors import CubbyError
from cubby_library.storage.db import connect, get_schema_version
from cubby_library.storage.object_keys import validate_object_key


@dataclass(frozen=True)
class DatabaseSnapshot:
    """备份数据库的一致性快照信息：版本、资产数与需随库备份的对象 key。"""

    schema_version: int
    asset_count: int
    object_keys: tuple[str, ...]


def inspect_database(db_path: Path) -> DatabaseSnapshot:
    """校验数据库可读并收集资产数、Schema 版本与所有被引用对象 key。"""
    if not db_path.is_file():
        raise CubbyError("NOT_FOUND", "数据库文件不存在", hint="确认数据目录下 data/library.db 是否存在")
    conn = connect(db_path)
    try:
        try:
            check = conn.execute("PRAGMA quick_check").fetchone()
            if check is None or str(check[0]).lower() != "ok":
                raise CubbyError("STORAGE_ERROR", "数据库完整性校验失败", hint="数据库可能已损坏，请使用其他备份")
            version = get_schema_version(conn)
            rows = conn.execute("SELECT asset_key, preview_key, proxy_key FROM assets").fetchall()
        except sqlite3.Error as exc:
            raise CubbyError("STORAGE_ERROR", "读取数据库备份信息失败", hint="检查数据库是否完整") from exc
    finally:
        conn.close()
    keys: set[str] = set()
    for row in rows:
        for value in (row["asset_key"], row["preview_key"], row["proxy_key"]):
            if value is None or str(value) == "":
                continue
            keys.add(validate_object_key(str(value)))
    return DatabaseSnapshot(schema_version=version, asset_count=len(rows), object_keys=tuple(sorted(keys)))


def snapshot_database(db_path: Path, target: Path) -> DatabaseSnapshot:
    """用 SQLite backup API 生成一致快照，再从快照读取对象引用，避免复制过程中数据库变化。"""
    if not db_path.is_file():
        raise CubbyError("NOT_FOUND", "数据库文件不存在", hint="先启动一次 Cubby 完成初始化后再备份")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        source = connect(db_path)
        try:
            dest = sqlite3.connect(str(target))
            try:
                source.backup(dest)
            finally:
                dest.close()
        finally:
            source.close()
    except CubbyError:
        raise
    except (OSError, sqlite3.Error) as exc:
        raise CubbyError("STORAGE_ERROR", "数据库快照失败", hint="检查磁盘空间与数据库状态后重试") from exc
    return inspect_database(target)
