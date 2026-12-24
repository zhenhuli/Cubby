"""SQLite 连接、Schema 迁移与迁移前备份（docs/03 §4）。"""

from __future__ import annotations

import errno
import importlib
import os
import sqlite3
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from cubby_library.errors import CubbyError

SCHEMA_VERSION = 7
_PRAGMAS = (
    "PRAGMA busy_timeout=5000",
    "PRAGMA journal_mode=WAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA synchronous=NORMAL",
)
_SCHEMA_STATEMENTS: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    (
        "CREATE TABLE api_tokens (token_id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, "
        "secret TEXT NOT NULL UNIQUE, permission TEXT NOT NULL CHECK (permission IN ('read','write')), "
        "enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_used_at TEXT)"
    ),
    (
        "CREATE TABLE assets (asset_id TEXT PRIMARY KEY, asset_key TEXT NOT NULL UNIQUE, "
        "file_hash TEXT NOT NULL UNIQUE, media_type TEXT NOT NULL CHECK (media_type IN ('image','video','audio')), "
        "category TEXT NOT NULL DEFAULT '', caption TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', "
        "extra_keywords_json TEXT NOT NULL DEFAULT '[]', attributes_json TEXT NOT NULL DEFAULT '{}', "
        "transcript TEXT NOT NULL DEFAULT '', technical_json TEXT NOT NULL DEFAULT '{}', "
        "preview_key TEXT, proxy_key TEXT, status TEXT NOT NULL DEFAULT 'active', "
        "revision INTEGER NOT NULL DEFAULT 1, owner TEXT NOT NULL DEFAULT '', batch_id TEXT NOT NULL DEFAULT '', "
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT)"
    ),
    "CREATE INDEX idx_assets_filter ON assets(media_type, category, status)",
    (
        "CREATE TABLE asset_tags (asset_id TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE, "
        "tag TEXT NOT NULL, origin TEXT NOT NULL DEFAULT 'manual', created_at TEXT NOT NULL, "
        "PRIMARY KEY (asset_id, tag))"
    ),
    "CREATE INDEX idx_asset_tags_tag ON asset_tags(tag)",
    (
        "CREATE VIRTUAL TABLE assets_fts USING fts5(asset_id UNINDEXED, caption, description, tags, "
        "extra_keywords, transcript, attributes_text, tokenize = 'trigram')"
    ),
    (
        "CREATE TABLE asset_embeddings (asset_id TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE, "
        "modality TEXT NOT NULL CHECK (modality IN ('text','image')), model TEXT NOT NULL, dim INTEGER NOT NULL, "
        "vec BLOB NOT NULL, text_hash TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (asset_id, modality))"
    ),
    (
        "CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor TEXT NOT NULL, "
        "action TEXT NOT NULL, asset_id TEXT, detail_json TEXT NOT NULL DEFAULT '{}')"
    ),
    "CREATE INDEX idx_audit_asset ON audit_log(asset_id, id)",
    "CREATE INDEX idx_audit_action ON audit_log(action, id)",
    (
        "CREATE TABLE usage_events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, "
        "event_type TEXT NOT NULL, asset_id TEXT, query TEXT, actor TEXT NOT NULL DEFAULT '', "
        "meta_json TEXT NOT NULL DEFAULT '{}')"
    ),
    "CREATE INDEX idx_usage_ts ON usage_events(ts)",
)


@dataclass(frozen=True)
class Migration:
    version: int
    statements: tuple[str, ...]
    handler: Callable[[sqlite3.Connection], None] | None = None


_VECTOR_FAILURES_STATEMENTS: tuple[str, ...] = (
    (
        "CREATE TABLE IF NOT EXISTS vector_failures (asset_id TEXT NOT NULL REFERENCES assets(asset_id) "
        "ON DELETE CASCADE, modality TEXT NOT NULL CHECK (modality IN ('text','image')), model TEXT NOT NULL, "
        "text_hash TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', failed_at TEXT NOT NULL, "
        "PRIMARY KEY (asset_id, modality))"
    ),
)

_TERM_SEARCH_STATEMENTS: tuple[str, ...] = (
    (
        "CREATE TABLE IF NOT EXISTS asset_terms (asset_id TEXT NOT NULL REFERENCES assets(asset_id) "
        "ON DELETE CASCADE, kind TEXT NOT NULL CHECK (kind IN ('tag','keyword')), term TEXT NOT NULL, "
        "PRIMARY KEY (asset_id, kind, term))"
    ),
    "CREATE INDEX IF NOT EXISTS idx_asset_terms_kind_term ON asset_terms(kind, term, asset_id)",
    "CREATE INDEX IF NOT EXISTS idx_assets_status_id ON assets(status, asset_id)",
    "CREATE INDEX IF NOT EXISTS idx_assets_status_created_id ON assets(status, created_at, asset_id)",
    ("CREATE INDEX IF NOT EXISTS idx_assets_status_created_desc_id ON assets(status, created_at DESC, asset_id ASC)"),
    (
        "CREATE TRIGGER IF NOT EXISTS trg_asset_terms_assets_ai AFTER INSERT ON assets BEGIN "
        "INSERT OR IGNORE INTO asset_terms(asset_id, kind, term) "
        "SELECT new.asset_id, 'keyword', je.value FROM json_each(CASE WHEN json_valid(new.extra_keywords_json) "
        "THEN new.extra_keywords_json ELSE '[]' END) AS je WHERE typeof(je.value) = 'text'; END"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS trg_asset_terms_assets_au AFTER UPDATE OF extra_keywords_json ON assets "
        "WHEN old.extra_keywords_json IS NOT new.extra_keywords_json BEGIN "
        "DELETE FROM asset_terms WHERE asset_id = old.asset_id AND kind = 'keyword'; "
        "INSERT OR IGNORE INTO asset_terms(asset_id, kind, term) "
        "SELECT new.asset_id, 'keyword', je.value FROM json_each(CASE WHEN json_valid(new.extra_keywords_json) "
        "THEN new.extra_keywords_json ELSE '[]' END) AS je WHERE typeof(je.value) = 'text'; END"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS trg_asset_terms_tags_ai AFTER INSERT ON asset_tags BEGIN "
        "INSERT OR IGNORE INTO asset_terms(asset_id, kind, term) VALUES(new.asset_id, 'tag', new.tag); END"
    ),
    (
        "CREATE TRIGGER IF NOT EXISTS trg_asset_terms_tags_ad AFTER DELETE ON asset_tags BEGIN "
        "DELETE FROM asset_terms WHERE asset_id = old.asset_id AND kind = 'tag' AND term = old.tag; END"
    ),
    "INSERT OR IGNORE INTO asset_terms(asset_id, kind, term) SELECT asset_id, 'tag', tag FROM asset_tags",
    (
        "INSERT OR IGNORE INTO asset_terms(asset_id, kind, term) "
        "SELECT asset_id, 'keyword', je.value FROM assets, json_each(CASE WHEN json_valid(extra_keywords_json) "
        "THEN extra_keywords_json ELSE '[]' END) AS je WHERE typeof(je.value) = 'text'"
    ),
)

_HOST_TOKEN_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE api_tokens ADD COLUMN is_host INTEGER NOT NULL DEFAULT 0",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_api_tokens_host ON api_tokens(is_host) WHERE is_host = 1",
)

_VISUAL_HASH_STATEMENTS: tuple[str, ...] = (
    (
        "CREATE TABLE IF NOT EXISTS asset_visual_hashes (asset_id TEXT PRIMARY KEY "
        "REFERENCES assets(asset_id) ON DELETE CASCADE, algorithm TEXT NOT NULL, hash TEXT NOT NULL, "
        "source_key TEXT NOT NULL, updated_at TEXT NOT NULL)"
    ),
    "CREATE INDEX IF NOT EXISTS idx_asset_visual_hashes_alg_hash ON asset_visual_hashes(algorithm, hash)",
)

_TOKEN_FTS_STATEMENTS: tuple[str, ...] = (
    (
        "CREATE VIRTUAL TABLE IF NOT EXISTS assets_token_fts USING fts5("
        "asset_id UNINDEXED, caption, tags, extra_keywords, description, filename, "
        "category_text, attributes_text, transcript, tokenize='unicode61')"
    ),
)


def _backfill_fts_v6(conn: sqlite3.Connection) -> None:
    """迁移 6 同事务回填两张 FTS 表并修正 tags 列双倍计权（延迟导入避免模块环）。"""
    from cubby_library.storage.search import rebuild_all_fts

    rebuild_all_fts(conn)


_EMBEDDINGS_VIEW_STATEMENTS: tuple[str, ...] = (
    "CREATE TABLE asset_embeddings_v7 ("
    "asset_id TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE, "
    "modality TEXT NOT NULL CHECK (modality IN ('text','image')), "
    "model TEXT NOT NULL, dim INTEGER NOT NULL, vec BLOB NOT NULL, "
    "text_hash TEXT NOT NULL, updated_at TEXT NOT NULL, view TEXT NOT NULL DEFAULT 'full', "
    "PRIMARY KEY (asset_id, modality, model, view))",
    "INSERT INTO asset_embeddings_v7(asset_id, modality, model, dim, vec, text_hash, updated_at, view) "
    "SELECT asset_id, modality, model, dim, vec, text_hash, updated_at, 'full' FROM asset_embeddings",
    "DROP TABLE asset_embeddings",
    "ALTER TABLE asset_embeddings_v7 RENAME TO asset_embeddings",
    "CREATE INDEX idx_asset_embeddings_model_view ON asset_embeddings(modality, model, view, asset_id)",
)


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, _SCHEMA_STATEMENTS),
    Migration(2, _VECTOR_FAILURES_STATEMENTS),
    Migration(3, _TERM_SEARCH_STATEMENTS),
    Migration(4, _HOST_TOKEN_STATEMENTS),
    Migration(5, _VISUAL_HASH_STATEMENTS),
    Migration(6, _TOKEN_FTS_STATEMENTS, handler=_backfill_fts_v6),
    Migration(7, _EMBEDDINGS_VIEW_STATEMENTS),
)


def utc_now_iso() -> str:
    """返回契约要求的 UTC ISO-8601 时间（秒精度）。"""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


_LOCK_RETRY_SECONDS = 0.1
_LOCK_CONTENTION_ERRNOS = frozenset({errno.EACCES, errno.EDEADLK, errno.EAGAIN})


def _lock_file_windows(handle: BinaryIO) -> None:
    """Windows 排他锁：以 LK_NBLCK 轮询等待，语义对齐 POSIX flock（避免 LK_LOCK 约 10 秒即失败）。"""
    msvcrt: Any = importlib.import_module("msvcrt")
    while True:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError as exc:
            if exc.errno not in _LOCK_CONTENTION_ERRNOS:
                raise
            time.sleep(_LOCK_RETRY_SECONDS)


def _lock_file(handle: BinaryIO) -> None:
    try:
        if os.name == "nt":
            _lock_file_windows(handle)
        else:
            fcntl: Any = importlib.import_module("fcntl")
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "数据库迁移锁获取失败", hint="稍后重试并检查 data/ 目录权限") from exc


def _unlock_file(handle: BinaryIO) -> None:
    with suppress(OSError):
        handle.seek(0)
        if os.name == "nt":
            msvcrt: Any = importlib.import_module("msvcrt")
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl: Any = importlib.import_module("fcntl")
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def _migration_lock(db_path: Path) -> Iterator[None]:
    """用旁路锁文件串行化首次建库/升级，避免多进程同时迁移或争用 WAL 初始化。"""
    lock_path = db_path.with_name(f"{db_path.name}.migrate.lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+b")
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "无法打开数据库", hint="检查 data/ 目录权限与磁盘状态") from exc
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        _lock_file(handle)
        try:
            yield
        finally:
            _unlock_file(handle)
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "数据库迁移失败", hint="检查数据库备份与日志") from exc
    finally:
        handle.close()


def connect(db_path: Path) -> sqlite3.Connection:
    """打开连接并设置 WAL / 外键 / 忙等待 / 同步级别；使用显式事务控制。"""
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        for pragma in _PRAGMAS:
            conn.execute(pragma)
        return conn
    except (OSError, sqlite3.Error) as exc:
        raise CubbyError("STORAGE_ERROR", "无法打开数据库", hint="检查 data/ 目录权限与磁盘状态") from exc


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """显式写事务：成功提交，异常回滚；加锁失败与提交失败统一映射为 STORAGE_ERROR。"""
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "数据库事务失败", hint="检查数据库状态后重试") from exc
    try:
        yield
        conn.execute("COMMIT")
    except Exception as exc:
        with suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        if isinstance(exc, CubbyError):
            raise
        if isinstance(exc, sqlite3.Error):
            raise CubbyError("STORAGE_ERROR", "数据库事务失败", hint="检查数据库状态后重试") from exc
        raise


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def get_schema_version(conn: sqlite3.Connection) -> int:
    """读取 schema_meta 中的 schema_version；无表/无记录视为版本 0。"""
    if not _table_exists(conn, "schema_meta"):
        return 0
    try:
        row = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "读取数据库版本失败") from exc
    if row is None:
        return 0
    try:
        return int(row["value"])
    except (TypeError, ValueError) as exc:
        raise CubbyError("STORAGE_ERROR", "数据库版本号损坏", hint="从 data/backups 恢复数据库") from exc


def backup_database(conn: sqlite3.Connection, backup_dir: Path) -> Path:
    """使用 SQLite backup API 生成迁移前备份。"""
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        target = backup_dir / f"library-{stamp}.db"
        dest = sqlite3.connect(str(target))
        try:
            conn.backup(dest)
        finally:
            dest.close()
        return target
    except (OSError, sqlite3.Error) as exc:
        raise CubbyError("STORAGE_ERROR", "数据库备份失败", hint="检查 data/backups 目录权限与磁盘空间") from exc


def _set_schema_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(
        "INSERT INTO schema_meta(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(version),),
    )


def _apply_migrations(conn: sqlite3.Connection, pending: Sequence[Migration]) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        for migration in pending:
            for statement in migration.statements:
                conn.execute(statement)
            if migration.handler is not None:
                migration.handler(conn)
        _set_schema_version(conn, pending[-1].version)
        conn.execute("COMMIT")
    except Exception as exc:
        with suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        raise CubbyError("STORAGE_ERROR", "数据库迁移失败", hint="检查数据库备份与日志") from exc


def _migrate_locked(
    db_path: Path,
    ordered: Sequence[Migration],
    target: int,
    backup_dir: Path | None,
) -> int:
    had_data = db_path.exists() and db_path.stat().st_size > 0
    conn = connect(db_path)
    try:
        current = get_schema_version(conn)
        if current > target:
            raise CubbyError("STORAGE_ERROR", "数据库版本高于当前程序支持", hint="升级程序或从备份恢复")
        if current == target:
            return current
        pending = [item for item in ordered if item.version > current]
        if had_data:
            backup_database(conn, backup_dir if backup_dir is not None else db_path.parent / "backups")
        _apply_migrations(conn, pending)
        return target
    finally:
        conn.close()


def migrate(
    db_path: Path,
    backup_dir: Path | None = None,
    migrations: Sequence[Migration] | None = None,
) -> int:
    """只前进迁移；已有数据且需要升级时先备份，全部迁移在一个事务内完成。"""
    selected = tuple(MIGRATIONS if migrations is None else migrations)
    if not selected:
        return 0
    ordered = tuple(sorted(selected, key=lambda item: item.version))
    target = ordered[-1].version
    with _migration_lock(db_path):
        return _migrate_locked(db_path, ordered, target, backup_dir)
