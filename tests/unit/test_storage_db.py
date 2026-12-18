from __future__ import annotations

import errno
import re
import shutil
import sqlite3
import sys
import threading
import types
from pathlib import Path
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.storage import db as db_module
from cubby_library.storage.db import (
    MIGRATIONS,
    SCHEMA_VERSION,
    Migration,
    backup_database,
    connect,
    get_schema_version,
    migrate,
    transaction,
    utc_now_iso,
)


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {str(row["name"]) for row in rows}


def _index_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
    return {str(row["name"]) for row in rows}


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def test_utc_now_iso_format() -> None:
    value = utc_now_iso()
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value)


def test_connect_sets_pragmas_and_creates_parent(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "data" / "library.db"
    conn = connect(db_path)
    try:
        assert db_path.is_file()
        assert conn.row_factory is sqlite3.Row
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1
    finally:
        conn.close()


def test_connect_failure_maps_storage_error(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("file", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        connect(blocker / "library.db")
    assert excinfo.value.code == "STORAGE_ERROR"


def test_migrate_new_database_creates_full_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "library.db"
    backup_dir = tmp_path / "backups"
    assert migrate(db_path, backup_dir=backup_dir) == SCHEMA_VERSION
    assert not backup_dir.exists()
    conn = connect(db_path)
    try:
        tables = _table_names(conn)
        expected_tables = {
            "schema_meta",
            "api_tokens",
            "assets",
            "asset_tags",
            "assets_fts",
            "asset_embeddings",
            "audit_log",
            "usage_events",
        }
        assert expected_tables <= tables
        assert {
            "idx_assets_filter",
            "idx_asset_tags_tag",
            "idx_audit_asset",
            "idx_audit_action",
            "idx_usage_ts",
        } <= _index_names(conn)
        assert get_schema_version(conn) == SCHEMA_VERSION
        conn.execute(
            "INSERT INTO assets_fts(asset_id, caption, description, tags, extra_keywords, transcript, attributes_text) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            ("as_0123456789ab", "sunset beach", "a calm sunset", "sunset sea", "", "", ""),
        )
        row = conn.execute("SELECT count(*) AS c FROM assets_fts WHERE assets_fts MATCH ?", ("sunset",)).fetchone()
        assert row["c"] == 1
    finally:
        conn.close()
    assert migrate(db_path, backup_dir=backup_dir) == SCHEMA_VERSION
    assert not backup_dir.exists()


def test_migrate_handles_zero_byte_database(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "library.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.touch()
    backup_dir = tmp_path / "backups"
    assert migrate(db_path, backup_dir=backup_dir) == SCHEMA_VERSION
    assert not backup_dir.exists()


def test_migrate_empty_migrations_returns_zero(tmp_path: Path) -> None:
    db_path = tmp_path / "empty.db"
    assert migrate(db_path, migrations=()) == 0
    assert not db_path.exists()


def test_transaction_commit_rollback_and_error_mapping(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        with transaction(conn):
            conn.execute("INSERT INTO schema_meta(key, value) VALUES('k1', 'v1')")
        assert conn.execute("SELECT value FROM schema_meta WHERE key='k1'").fetchone()["value"] == "v1"

        with pytest.raises(RuntimeError), transaction(conn):
            conn.execute("INSERT INTO schema_meta(key, value) VALUES('k2', 'v2')")
            raise RuntimeError("boom")
        assert conn.execute("SELECT 1 FROM schema_meta WHERE key='k2'").fetchone() is None

        with pytest.raises(CubbyError) as excinfo, transaction(conn):
            conn.execute("INSERT INTO missing_table VALUES(1)")
        assert excinfo.value.code == "STORAGE_ERROR"
        assert conn.execute("SELECT 1 FROM schema_meta WHERE key='k2'").fetchone() is None

        sentinel = CubbyError("INVALID_ARGUMENT", "bad input")
        with pytest.raises(CubbyError) as excinfo, transaction(conn):
            conn.execute("INSERT INTO schema_meta(key, value) VALUES('k3', 'v3')")
            raise sentinel
        assert excinfo.value is sentinel
        assert conn.execute("SELECT 1 FROM schema_meta WHERE key='k3'").fetchone() is None
    finally:
        conn.close()


def test_migrate_upgrades_existing_database_with_backup(tmp_path: Path) -> None:
    migrations = (
        Migration(1, ("CREATE TABLE demo (id INTEGER PRIMARY KEY, name TEXT NOT NULL)",)),
        Migration(2, ("ALTER TABLE demo ADD COLUMN note TEXT",)),
    )
    db_path = tmp_path / "data" / "library.db"
    backup_dir = tmp_path / "custom-backups"
    assert migrate(db_path, backup_dir=backup_dir, migrations=migrations[:1]) == 1
    conn = connect(db_path)
    try:
        with transaction(conn):
            conn.execute("INSERT INTO demo(name) VALUES('alpha')")
    finally:
        conn.close()
    assert migrate(db_path, backup_dir=backup_dir, migrations=migrations) == 2
    backups = sorted(backup_dir.glob("library-*.db"))
    assert len(backups) == 1
    assert re.fullmatch(r"library-\d{8}T\d{12}Z\.db", backups[0].name)

    backup_conn = connect(backups[0])
    try:
        assert get_schema_version(backup_conn) == 1
        columns = {str(row["name"]) for row in backup_conn.execute("PRAGMA table_info(demo)").fetchall()}
        assert columns == {"id", "name"}
        rows = backup_conn.execute("SELECT name FROM demo").fetchall()
        assert [row["name"] for row in rows] == ["alpha"]
    finally:
        backup_conn.close()

    conn = connect(db_path)
    try:
        assert get_schema_version(conn) == 2
        columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(demo)").fetchall()}
        assert columns == {"id", "name", "note"}
        rows = conn.execute("SELECT name, note FROM demo").fetchall()
        assert [(row["name"], row["note"]) for row in rows] == [("alpha", None)]
    finally:
        conn.close()


def test_migrate_uses_default_backup_directory(tmp_path: Path) -> None:
    migrations = (
        Migration(1, ("CREATE TABLE demo (id INTEGER PRIMARY KEY)",)),
        Migration(2, ("ALTER TABLE demo ADD COLUMN extra TEXT",)),
    )
    db_path = tmp_path / "run" / "data" / "library.db"
    migrate(db_path, migrations=migrations[:1])
    conn = connect(db_path)
    try:
        conn.execute("INSERT INTO demo(id) VALUES(1)")
    finally:
        conn.close()
    migrate(db_path, migrations=migrations)
    backups = list((db_path.parent / "backups").glob("library-*.db"))
    assert len(backups) == 1


def test_migrate_failure_on_new_database_rolls_back(tmp_path: Path) -> None:
    bad = (Migration(1, ("CREATE TABLE good (id INTEGER)", "CREATE TABLE bad (")),)
    db_path = tmp_path / "data" / "library.db"
    with pytest.raises(CubbyError) as excinfo:
        migrate(db_path, migrations=bad)
    assert excinfo.value.code == "STORAGE_ERROR"
    conn = connect(db_path)
    try:
        assert get_schema_version(conn) == 0
        assert not _has_table(conn, "good")
        assert not _has_table(conn, "schema_meta")
    finally:
        conn.close()


def test_migrate_failure_on_upgrade_keeps_original_and_backup_restorable(tmp_path: Path) -> None:
    v1 = (Migration(1, ("CREATE TABLE demo (id INTEGER PRIMARY KEY, name TEXT NOT NULL)",)),)
    broken_v2 = (
        v1[0],
        Migration(2, ("INSERT INTO demo(name) VALUES('temp')", "THIS IS NOT SQL")),
    )
    db_path = tmp_path / "data" / "library.db"
    backup_dir = tmp_path / "backups"
    migrate(db_path, migrations=v1)
    conn = connect(db_path)
    try:
        with transaction(conn):
            conn.execute("INSERT INTO demo(name) VALUES('alpha')")
    finally:
        conn.close()

    with pytest.raises(CubbyError) as excinfo:
        migrate(db_path, backup_dir=backup_dir, migrations=broken_v2)
    assert excinfo.value.code == "STORAGE_ERROR"

    backups = sorted(backup_dir.glob("library-*.db"))
    assert len(backups) == 1
    conn = connect(db_path)
    try:
        assert get_schema_version(conn) == 1
        rows = conn.execute("SELECT name FROM demo").fetchall()
        assert [row["name"] for row in rows] == ["alpha"]
    finally:
        conn.close()

    restored_path = tmp_path / "restored" / "library.db"
    restored_path.parent.mkdir(parents=True)
    shutil.copyfile(backups[0], restored_path)
    restored = connect(restored_path)
    try:
        assert get_schema_version(restored) == 1
        rows = restored.execute("SELECT name FROM demo").fetchall()
        assert [row["name"] for row in rows] == ["alpha"]
    finally:
        restored.close()


def test_migrate_refuses_database_newer_than_program(tmp_path: Path) -> None:
    migrations = (
        Migration(1, ("CREATE TABLE demo (id INTEGER PRIMARY KEY)",)),
        Migration(2, ("ALTER TABLE demo ADD COLUMN note TEXT",)),
    )
    db_path = tmp_path / "data" / "library.db"
    migrate(db_path, migrations=migrations)
    with pytest.raises(CubbyError) as excinfo:
        migrate(db_path, migrations=migrations[:1])
    assert excinfo.value.code == "STORAGE_ERROR"
    conn = connect(db_path)
    try:
        assert get_schema_version(conn) == 2
    finally:
        conn.close()


def test_migrate_uses_default_migrations(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    assert migrate(db_path) == max(item.version for item in MIGRATIONS)


def test_get_schema_version_variants(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.db"
    conn = connect(raw_path)
    try:
        assert get_schema_version(conn) == 0
        conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        assert get_schema_version(conn) == 0
        conn.execute("INSERT INTO schema_meta(key, value) VALUES('schema_version', 'abc')")
        with pytest.raises(CubbyError) as excinfo:
            get_schema_version(conn)
        assert excinfo.value.code == "STORAGE_ERROR"
    finally:
        conn.close()

    broken_path = tmp_path / "broken-meta.db"
    conn = connect(broken_path)
    try:
        conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY)")
        with pytest.raises(CubbyError) as excinfo:
            get_schema_version(conn)
        assert excinfo.value.code == "STORAGE_ERROR"
    finally:
        conn.close()


def test_backup_database_failure_maps_storage_error(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    conn = connect(db_path)
    blocker = tmp_path / "blocked"
    blocker.write_text("file", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        backup_database(conn, blocker)
    assert excinfo.value.code == "STORAGE_ERROR"
    conn.close()
    with pytest.raises(CubbyError) as excinfo:
        backup_database(conn, tmp_path / "backups")
    assert excinfo.value.code == "STORAGE_ERROR"


def test_migration_v3_backfills_and_maintains_asset_terms(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    assert migrate(db_path, migrations=MIGRATIONS[:2]) == 2
    conn = connect(db_path)
    try:
        with transaction(conn):
            conn.execute(
                "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, caption, extra_keywords_json, "
                "created_at, updated_at) VALUES(?, ?, ?, 'image', 'cat', ?, ?, ?)",
                (
                    "as_0123456789ab",
                    "images/2026/12/abcdef012345.png",
                    "a" * 64,
                    '["猫","动物"]',
                    utc_now_iso(),
                    utc_now_iso(),
                ),
            )
            conn.execute(
                "INSERT INTO asset_tags(asset_id, tag, created_at) VALUES(?, ?, ?)",
                ("as_0123456789ab", "宠物", utc_now_iso()),
            )
    finally:
        conn.close()
    assert migrate(db_path) == SCHEMA_VERSION
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT kind, term FROM asset_terms WHERE asset_id=? ORDER BY kind, term", ("as_0123456789ab",)
        ).fetchall()
        assert [(row["kind"], row["term"]) for row in rows] == [
            ("keyword", "动物"),
            ("keyword", "猫"),
            ("tag", "宠物"),
        ]
        conn.execute("UPDATE assets SET extra_keywords_json=? WHERE asset_id=?", ('["狗"]', "as_0123456789ab"))
        conn.execute("DELETE FROM asset_tags WHERE asset_id=?", ("as_0123456789ab",))
        conn.execute(
            "INSERT INTO asset_tags(asset_id, tag, created_at) VALUES(?, ?, ?)",
            ("as_0123456789ab", "新标签", utc_now_iso()),
        )
        conn.execute("UPDATE assets SET extra_keywords_json='{bad' WHERE asset_id=?", ("as_0123456789ab",))
        conn.commit()
        rows = conn.execute(
            "SELECT kind, term FROM asset_terms WHERE asset_id=? ORDER BY kind, term", ("as_0123456789ab",)
        ).fetchall()
        assert [(row["kind"], row["term"]) for row in rows] == [("tag", "新标签")]
        conn.execute("DELETE FROM assets WHERE asset_id=?", ("as_0123456789ab",))
        conn.commit()
        assert conn.execute("SELECT count(*) AS total FROM asset_terms").fetchone()["total"] == 0
    finally:
        conn.close()


def _fake_msvcrt(attempts: list[tuple[int, int, int]], outcomes: list[Exception | None]) -> types.ModuleType:
    fake = types.ModuleType("msvcrt")
    fake.LK_NBLCK = 2  # type: ignore[attr-defined]
    fake.LK_UNLCK = 0  # type: ignore[attr-defined]

    def fake_locking(fd: int, mode: int, nbytes: int) -> None:
        attempts.append((fd, mode, nbytes))
        if mode == 2 and outcomes:
            outcome = outcomes.pop(0)
            if outcome is not None:
                raise outcome

    fake.locking = fake_locking  # type: ignore[attr-defined]
    return fake


def test_windows_lock_retries_on_contention(tmp_path: Path, monkeypatch: Any) -> None:
    attempts: list[tuple[int, int, int]] = []
    outcomes: list[Exception | None] = [OSError(errno.EACCES, "locked"), OSError(errno.EDEADLK, "deadlock"), None]
    monkeypatch.setitem(sys.modules, "msvcrt", _fake_msvcrt(attempts, outcomes))
    monkeypatch.setattr(db_module.os, "name", "nt")
    monkeypatch.setattr(db_module.time, "sleep", lambda seconds: None)
    lock_path = tmp_path / "library.db.migrate.lock"
    with lock_path.open("a+b") as handle:
        db_module._lock_file(handle)
        db_module._unlock_file(handle)
    assert [item[1] for item in attempts] == [2, 2, 2, 0]
    assert all(item[2] == 1 for item in attempts)
    assert attempts[0][0] == attempts[-1][0]


def test_windows_lock_maps_unexpected_oserror(tmp_path: Path, monkeypatch: Any) -> None:
    attempts: list[tuple[int, int, int]] = []
    monkeypatch.setitem(sys.modules, "msvcrt", _fake_msvcrt(attempts, [OSError(errno.EBADF, "bad fd")]))
    monkeypatch.setattr(db_module.os, "name", "nt")
    monkeypatch.setattr(db_module.time, "sleep", lambda seconds: None)
    lock_path = tmp_path / "library.db.migrate.lock"
    with lock_path.open("a+b") as handle, pytest.raises(CubbyError) as excinfo:
        db_module._lock_file(handle)
    assert excinfo.value.code == "STORAGE_ERROR"
    assert len(attempts) == 1


def test_transaction_begin_failure_maps_storage_error(tmp_path: Path) -> None:
    """回归：写锁等待超时（BEGIN IMMEDIATE 失败）统一映射 STORAGE_ERROR，不泄漏裸 sqlite3 异常。"""
    db_path = tmp_path / "library.db"
    migrate(db_path)
    holder = connect(db_path)
    contender = connect(db_path)
    try:
        holder.execute("BEGIN IMMEDIATE")
        contender.execute("PRAGMA busy_timeout = 1")
        with pytest.raises(CubbyError) as excinfo, transaction(contender):
            pass
        assert excinfo.value.code == "STORAGE_ERROR"
    finally:
        holder.execute("ROLLBACK")
        holder.close()
        contender.close()


def test_migrate_concurrent_first_start_succeeds(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "library.db"
    barrier = threading.Barrier(2)
    results: list[int] = []
    errors: list[BaseException] = []

    def worker() -> None:
        barrier.wait()
        try:
            results.append(migrate(db_path))
        except BaseException as exc:  # 保留线程内失败供断言
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert not errors
    assert sorted(results) == [SCHEMA_VERSION, SCHEMA_VERSION]
    conn = connect(db_path)
    try:
        assert get_schema_version(conn) == SCHEMA_VERSION
    finally:
        conn.close()


def test_foreign_keys_cascade_and_check_constraints(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, caption, created_at, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (
                "as_0123456789ab",
                "images/2026/12/abcdef012345.png",
                "a" * 64,
                "image",
                "cat",
                utc_now_iso(),
                utc_now_iso(),
            ),
        )
        conn.execute(
            "INSERT INTO asset_tags(asset_id, tag, created_at) VALUES(?, ?, ?)",
            ("as_0123456789ab", "猫", utc_now_iso()),
        )
        conn.execute(
            "INSERT INTO asset_embeddings(asset_id, modality, model, dim, vec, text_hash, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            ("as_0123456789ab", "text", "demo", 2, b"\x00\x01", "h", utc_now_iso()),
        )
        conn.execute("DELETE FROM assets WHERE asset_id=?", ("as_0123456789ab",))
        assert conn.execute("SELECT count(*) AS c FROM asset_tags").fetchone()["c"] == 0
        assert conn.execute("SELECT count(*) AS c FROM asset_embeddings").fetchone()["c"] == 0

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, caption, created_at, updated_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (
                    "as_0123456789ac",
                    "images/2026/12/abcdef012346.png",
                    "b" * 64,
                    "text",
                    "bad",
                    utc_now_iso(),
                    utc_now_iso(),
                ),
            )
    finally:
        conn.close()
