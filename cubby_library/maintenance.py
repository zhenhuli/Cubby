"""每日维护：保留期清理与孤儿对象回收（docs/06 §4–5、docs/03 §1）。

启动时执行一次，此后在后台线程按固定间隔执行；数据库不可读时绝不删除任何对象文件。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import stat
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cubby_library.config import RetentionConfig
from cubby_library.errors import CubbyError
from cubby_library.storage.db import connect, transaction
from cubby_library.storage.objects import ObjectStore
from cubby_library.storage.visual_hashes import list_missing_visual_hashes, save_visual_hash_for_existing
from cubby_library.visual_hash import VISUAL_HASH_ALGORITHM, compute_visual_hash

_LOG = logging.getLogger(__name__)
MAINTENANCE_INTERVAL_SECONDS = 24 * 60 * 60
ORPHAN_GRACE_DAYS = 7
VISUAL_HASH_BACKFILL_LIMIT = 200
_OBJECT_REF_COLUMNS = ("asset_key", "preview_key", "proxy_key")


@dataclass(frozen=True)
class MaintenanceReport:
    audit_deleted: int
    usage_deleted: int
    objects_deleted: int
    parts_deleted: int
    errors: int
    visual_hashes_updated: int = 0


def _as_utc(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _cutoff_iso(moment: datetime, days: int) -> str:
    return (moment - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _delete_before(conn: sqlite3.Connection, table: str, cutoff: str) -> int:
    try:
        cursor = conn.execute(f"DELETE FROM {table} WHERE ts < ?", (cutoff,))
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "清理过期记录失败", hint="检查数据库状态") from exc
    return int(cursor.rowcount or 0)


def prune_retention(
    db_path: Path,
    retention: RetentionConfig,
    *,
    now: datetime | None = None,
) -> tuple[int, int]:
    """删除超过保留期的审计与用量明细（ts 为 UTC ISO 字符串，按字典序小于截止时间）。"""
    moment = _as_utc(now)
    audit_cutoff = _cutoff_iso(moment, retention.audit_days)
    usage_cutoff = _cutoff_iso(moment, retention.usage_days)
    conn = connect(db_path)
    try:
        with transaction(conn):
            audit_deleted = _delete_before(conn, "audit_log", audit_cutoff)
            usage_deleted = _delete_before(conn, "usage_events", usage_cutoff)
    finally:
        conn.close()
    return audit_deleted, usage_deleted


def _referenced_keys(conn: sqlite3.Connection) -> set[str]:
    try:
        rows = conn.execute("SELECT asset_key, preview_key, proxy_key FROM assets").fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "读取对象引用失败", hint="检查数据库状态") from exc
    keys: set[str] = set()
    for row in rows:
        for column in _OBJECT_REF_COLUMNS:
            value = row[column]
            if isinstance(value, str) and value:
                keys.add(value)
    return keys


def _read_referenced_keys(db_path: Path) -> set[str]:
    conn = connect(db_path)
    try:
        return _referenced_keys(conn)
    finally:
        conn.close()


def _delete_orphan_file(path: Path, rel: str, cutoff_ts: float) -> str:
    """处理单个文件：返回 deleted / part / kept / error。"""
    try:
        info = path.lstat()
    except OSError:
        _LOG.debug("无法读取对象文件状态：%s", rel, exc_info=True)
        return "error"
    if not stat.S_ISREG(info.st_mode) or info.st_mtime >= cutoff_ts:
        return "kept"
    try:
        path.unlink()
    except FileNotFoundError:
        return "kept"
    except OSError:
        _LOG.debug("无法删除孤儿对象文件：%s", rel, exc_info=True)
        return "error"
    return "part" if rel.endswith(".part") else "deleted"


def gc_orphan_objects(
    db_path: Path,
    objects_root: Path,
    *,
    grace_days: int = ORPHAN_GRACE_DAYS,
    now: datetime | None = None,
) -> tuple[int, int, int]:
    """删除未被数据库引用且超过宽限期的对象文件与遗留 .part；返回 (对象数, .part 数, 错误数)。"""
    if grace_days < 0:
        raise CubbyError("INVALID_ARGUMENT", "宽限天数不能为负数")
    referenced = _read_referenced_keys(db_path)
    if not objects_root.is_dir():
        return 0, 0, 0
    cutoff_ts = _as_utc(now).timestamp() - grace_days * 86400
    counts = {"deleted": 0, "part": 0, "error": 0}
    for dirpath, _dirnames, filenames in os.walk(objects_root, followlinks=False):
        for name in filenames:
            path = Path(dirpath) / name
            rel = path.relative_to(objects_root).as_posix()
            if rel in referenced:
                continue
            outcome = _delete_orphan_file(path, rel, cutoff_ts)
            if outcome in counts:
                counts[outcome] += 1
    return counts["deleted"], counts["part"], counts["error"]


def backfill_visual_hashes(
    db_path: Path,
    objects_root: Path,
    *,
    limit: int = VISUAL_HASH_BACKFILL_LIMIT,
) -> int:
    """为存量图片/视频封面分批补算感知哈希；返回本轮写入条数。"""
    conn = connect(db_path)
    try:
        targets = list_missing_visual_hashes(conn, algorithm=VISUAL_HASH_ALGORITHM, limit=limit)
    finally:
        conn.close()
    if not targets:
        return 0
    objects = ObjectStore(objects_root)
    computed: list[tuple[str, str, str]] = []
    for target in targets:
        if not objects.exists(target.source_key):
            continue
        try:
            data = objects.read_bytes(target.source_key)
        except CubbyError:
            continue
        hash_value = compute_visual_hash(data)
        computed.append((target.asset_id, target.source_key, hash_value or ""))
    if not computed:
        return 0
    updated = 0
    conn = connect(db_path)
    try:
        for asset_id, source_key, hash_value in computed:
            with transaction(conn):
                saved = save_visual_hash_for_existing(
                    conn,
                    asset_id=asset_id,
                    algorithm=VISUAL_HASH_ALGORITHM,
                    hash_value=hash_value,
                    source_key=source_key,
                )
            if saved:
                updated += 1
    finally:
        conn.close()
    return updated


def run_maintenance(
    db_path: Path,
    objects_root: Path,
    retention: RetentionConfig,
    *,
    grace_days: int = ORPHAN_GRACE_DAYS,
    now: datetime | None = None,
) -> MaintenanceReport:
    """执行一轮维护：先清理过期审计/用量，再回收过期孤儿对象，并补齐存量感知哈希。"""
    moment = _as_utc(now)
    audit_deleted, usage_deleted = prune_retention(db_path, retention, now=moment)
    objects_deleted, parts_deleted, errors = gc_orphan_objects(db_path, objects_root, grace_days=grace_days, now=moment)
    hashes_updated = backfill_visual_hashes(db_path, objects_root)
    return MaintenanceReport(
        audit_deleted=audit_deleted,
        usage_deleted=usage_deleted,
        objects_deleted=objects_deleted,
        parts_deleted=parts_deleted,
        errors=errors,
        visual_hashes_updated=hashes_updated,
    )


class MaintenanceWorker:
    """启动时立即执行一轮维护，之后每隔固定间隔在后台线程执行；失败只记日志不中断服务。"""

    def __init__(
        self,
        *,
        db_path: Path,
        objects_root: Path,
        retention: RetentionConfig,
        interval_seconds: float = MAINTENANCE_INTERVAL_SECONDS,
        orphan_grace_days: int = ORPHAN_GRACE_DAYS,
    ) -> None:
        if interval_seconds <= 0:
            raise CubbyError("INVALID_ARGUMENT", "维护间隔必须为正数")
        if orphan_grace_days < 0:
            raise CubbyError("INVALID_ARGUMENT", "宽限天数不能为负数")
        self._db_path = db_path
        self._objects_root = objects_root
        self._retention = retention
        self._interval_seconds = interval_seconds
        self._orphan_grace_days = orphan_grace_days
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def run_once(self, *, now: datetime | None = None) -> MaintenanceReport | None:
        try:
            return run_maintenance(
                self._db_path,
                self._objects_root,
                self._retention,
                grace_days=self._orphan_grace_days,
                now=now,
            )
        except Exception:
            _LOG.warning("Cubby 维护任务执行失败", exc_info=True)
            return None

    def start(self) -> None:
        if self.running:
            return
        self._stop_event.clear()
        self.run_once()
        thread = threading.Thread(target=self._loop, name="cubby-maintenance", daemon=True)
        self._thread = thread
        thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is None:
            return
        thread.join(timeout=timeout)
        if not thread.is_alive():
            self._thread = None

    def _loop(self) -> None:
        while not self._stop_event.wait(self._interval_seconds):
            self.run_once()
