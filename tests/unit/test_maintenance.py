from __future__ import annotations

import logging
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from cubby_library.config import RetentionConfig
from cubby_library.errors import CubbyError
from cubby_library.interfaces.context import build_context
from cubby_library.maintenance import (
    MaintenanceReport,
    MaintenanceWorker,
    gc_orphan_objects,
    prune_retention,
    run_maintenance,
)
from cubby_library.storage.audit import list_audit, record_audit
from cubby_library.storage.db import connect, migrate
from cubby_library.storage.usage import list_usage_events, record_usage
from tests.helpers import create_video, harness, make_home, tool_ok


def _prepare_db(home: Path) -> Path:
    db_path = home / "data" / "library.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    migrate(db_path)
    return db_path


def _touch(path: Path, *, days_ago: float, now: datetime, content: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    stamp = now.timestamp() - days_ago * 86400
    os.utime(path, (stamp, stamp))
    return path


def test_prune_retention_deletes_only_rows_before_cutoff(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    db_path = _prepare_db(home)
    now = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)
    conn = connect(db_path)
    try:
        record_audit(conn, actor="本机", action="asset.create", ts="2025-12-19T11:59:59Z")
        record_audit(conn, actor="本机", action="asset.create", ts="2025-12-19T12:00:00Z")
        record_audit(conn, actor="本机", action="asset.create", ts="2026-12-19T12:00:00Z")
        record_usage(conn, "search", actor="本机", ts="2026-09-20T11:59:59Z")
        record_usage(conn, "search", actor="本机", ts="2026-09-20T12:00:00Z")
        record_usage(conn, "search", actor="本机", ts="2026-12-19T12:00:00Z")
    finally:
        conn.close()
    assert prune_retention(db_path, RetentionConfig(usage_days=90, audit_days=365), now=now) == (1, 1)
    conn = connect(db_path)
    try:
        assert [entry.ts for entry in list_audit(conn, limit=10)] == [
            "2026-12-19T12:00:00Z",
            "2025-12-19T12:00:00Z",
        ]
        assert [event.ts for event in list_usage_events(conn)] == [
            "2026-09-20T12:00:00Z",
            "2026-12-19T12:00:00Z",
        ]
    finally:
        conn.close()


def test_prune_retention_maps_missing_tables_to_storage_error(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    db_path = home / "data" / "library.db"
    with pytest.raises(CubbyError) as excinfo:
        prune_retention(db_path, RetentionConfig(usage_days=90, audit_days=365))
    assert excinfo.value.code == "STORAGE_ERROR"


def test_gc_orphan_objects_keeps_referenced_fresh_and_deletes_expired(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    now = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)
    with harness(home, start_maintenance=False) as (ctx, main, files):
        video = create_video(main, files)["asset"]
        tool_ok(main, "archive_asset", {"asset_id": video["asset_id"]})
        objects_root = ctx.objects_root
        asset_path = objects_root / video["asset_key"]
        preview_path = objects_root / video["preview_key"]
        old_stamp = now.timestamp() - 30 * 86400
        for path in (asset_path, preview_path):
            os.utime(path, (old_stamp, old_stamp))
        stale_orphan = _touch(objects_root / "images" / "2025" / "01" / "aaaaaaaaaaaa.png", days_ago=8, now=now)
        fresh_orphan = _touch(objects_root / "images" / "2025" / "01" / "bbbbbbbbbbbb.png", days_ago=1, now=now)
        stale_part = _touch(objects_root / "videos" / "2025" / "01" / "cccccccccccc.mp4.part", days_ago=8, now=now)
        fresh_part = _touch(objects_root / "videos" / "2025" / "01" / "dddddddddddd.mp4.part", days_ago=1, now=now)
        stale_sibling_part = _touch(asset_path.with_name(asset_path.name + ".part"), days_ago=8, now=now)
        assert gc_orphan_objects(ctx.db_path, objects_root, grace_days=7, now=now) == (1, 2, 0)
        assert not stale_orphan.exists()
        assert fresh_orphan.exists()
        assert not stale_part.exists()
        assert fresh_part.exists()
        assert not stale_sibling_part.exists()
        assert asset_path.exists() and preview_path.exists()
        # 对象目录不存在时直接返回零计数
        assert gc_orphan_objects(ctx.db_path, ctx.home / "data" / "missing", grace_days=7, now=now) == (0, 0, 0)


def test_gc_orphan_objects_continues_after_single_file_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = make_home(tmp_path)
    db_path = _prepare_db(home)
    now = datetime(2026, 12, 10, tzinfo=UTC)
    objects_root = home / "data" / "objects"
    unlink_fails = _touch(objects_root / "images" / "2025" / "01" / "aaaaaaaaaaaa.png", days_ago=10, now=now)
    stat_fails = _touch(objects_root / "images" / "2025" / "01" / "bbbbbbbbbbbb.png", days_ago=10, now=now)
    vanishes = _touch(objects_root / "images" / "2025" / "01" / "cccccccccccc.png", days_ago=10, now=now)
    deleted = _touch(objects_root / "images" / "2025" / "01" / "dddddddddddd.png", days_ago=10, now=now)
    original_unlink = Path.unlink
    original_lstat = Path.lstat

    def flaky_unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self == unlink_fails:
            raise OSError("模拟删除失败")
        if self == vanishes:
            raise FileNotFoundError("已被其他进程删除")
        original_unlink(self, *args, **kwargs)

    def flaky_lstat(self: Path, *args: Any, **kwargs: Any) -> os.stat_result:
        if self == stat_fails:
            raise OSError("模拟读取状态失败")
        return original_lstat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)
    monkeypatch.setattr(Path, "lstat", flaky_lstat)
    assert gc_orphan_objects(db_path, objects_root, grace_days=7, now=now) == (1, 0, 2)
    assert unlink_fails.exists() and stat_fails.exists() and vanishes.exists()
    assert not deleted.exists()


def test_gc_orphan_objects_aborts_without_deleting_when_refs_unreadable(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    db_path = home / "data" / "library.db"
    objects_root = home / "data" / "objects"
    now = datetime(2026, 12, 10, tzinfo=UTC)
    old_file = _touch(objects_root / "images" / "2025" / "01" / "aaaaaaaaaaaa.png", days_ago=10, now=now)
    with pytest.raises(CubbyError) as excinfo:
        gc_orphan_objects(db_path, objects_root, grace_days=7, now=now)
    assert excinfo.value.code == "STORAGE_ERROR"
    assert old_file.exists()


def test_gc_orphan_objects_rejects_negative_grace(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    db_path = _prepare_db(home)
    with pytest.raises(CubbyError) as excinfo:
        gc_orphan_objects(db_path, home / "data" / "objects", grace_days=-1)
    assert excinfo.value.code == "INVALID_ARGUMENT"


def test_run_maintenance_combines_prune_and_gc(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    db_path = _prepare_db(home)
    objects_root = home / "data" / "objects"
    naive_now = datetime(2026, 12, 19, 12, 0, 0)
    conn = connect(db_path)
    try:
        record_audit(conn, actor="本机", action="asset.create", ts="2024-01-01T00:00:00Z")
        record_usage(conn, "search", actor="本机", ts="2024-01-01T00:00:00Z")
    finally:
        conn.close()
    old_file = _touch(
        objects_root / "images" / "2025" / "01" / "aaaaaaaaaaaa.png", days_ago=30, now=naive_now.replace(tzinfo=UTC)
    )
    report = run_maintenance(
        db_path, objects_root, RetentionConfig(usage_days=90, audit_days=365), now=naive_now, grace_days=7
    )
    assert report == MaintenanceReport(audit_deleted=1, usage_deleted=1, objects_deleted=1, parts_deleted=0, errors=0)
    assert not old_file.exists()


def test_run_maintenance_default_now_on_empty_home(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    db_path = _prepare_db(home)
    report = run_maintenance(db_path, home / "data" / "objects", RetentionConfig(usage_days=90, audit_days=365))
    assert report == MaintenanceReport(0, 0, 0, 0, 0)


def test_maintenance_worker_runs_at_startup_periodically_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = make_home(tmp_path)
    db_path = _prepare_db(home)
    objects_root = home / "data" / "objects"
    objects_root.mkdir(parents=True, exist_ok=True)
    calls = threading.Event()
    second_call = threading.Event()
    counts = {"n": 0}
    count_lock = threading.Lock()

    def fake_run_maintenance(*args: Any, **kwargs: Any) -> MaintenanceReport:
        with count_lock:
            counts["n"] += 1
            current = counts["n"]
        calls.set()
        if current >= 2:
            second_call.set()
        return MaintenanceReport(0, 0, 0, 0, 0)

    monkeypatch.setattr("cubby_library.maintenance.run_maintenance", fake_run_maintenance)
    worker = MaintenanceWorker(
        db_path=db_path,
        objects_root=objects_root,
        retention=RetentionConfig(usage_days=90, audit_days=365),
        interval_seconds=0.05,
    )
    assert not worker.running
    worker.start()
    assert worker.running
    assert calls.is_set()
    assert second_call.wait(2.0)
    worker.start()
    worker.stop()
    assert not worker.running
    worker.stop()
    calls.clear()
    worker.start()
    assert calls.is_set()
    worker.stop()
    assert not worker.running


def test_maintenance_worker_swallows_failures_and_logs_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    home = make_home(tmp_path)
    db_path = _prepare_db(home)
    objects_root = home / "data" / "objects"
    attempts = {"n": 0}
    second_call = threading.Event()

    def failing_run_maintenance(*args: Any, **kwargs: Any) -> MaintenanceReport:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise CubbyError("STORAGE_ERROR", "模拟维护失败")
        second_call.set()
        return MaintenanceReport(0, 0, 0, 0, 0)

    monkeypatch.setattr("cubby_library.maintenance.run_maintenance", failing_run_maintenance)
    worker = MaintenanceWorker(
        db_path=db_path,
        objects_root=objects_root,
        retention=RetentionConfig(usage_days=90, audit_days=365),
        interval_seconds=0.05,
    )
    with caplog.at_level(logging.WARNING, logger="cubby_library.maintenance"):
        worker.start()
        assert second_call.wait(2.0)
        worker.stop()
    assert attempts["n"] >= 2
    assert any("维护任务执行失败" in record.message for record in caplog.records)
    assert worker.run_once() == MaintenanceReport(0, 0, 0, 0, 0)


def test_maintenance_worker_validates_params(tmp_path: Path) -> None:
    retention = RetentionConfig(usage_days=90, audit_days=365)
    with pytest.raises(CubbyError) as excinfo:
        MaintenanceWorker(db_path=tmp_path / "db", objects_root=tmp_path, retention=retention, interval_seconds=0)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError):
        MaintenanceWorker(db_path=tmp_path / "db", objects_root=tmp_path, retention=retention, orphan_grace_days=-1)


def test_build_context_runs_maintenance_on_startup_and_stops_on_close(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    now = datetime.now(UTC)
    ctx = build_context(home, start_worker=False, start_maintenance=False)
    try:
        assert ctx.maintenance is not None and not ctx.maintenance.running
        conn = connect(ctx.db_path)
        try:
            record_audit(conn, actor="本机", action="asset.create", ts="2020-01-01T00:00:00Z")
        finally:
            conn.close()
        orphan = _touch(ctx.objects_root / "images" / "2025" / "01" / "aaaaaaaaaaaa.png", days_ago=30, now=now)
    finally:
        ctx.close()
    ctx2 = build_context(home, start_worker=False)
    try:
        assert ctx2.maintenance is not None and ctx2.maintenance.running
        conn = connect(ctx2.db_path)
        try:
            assert list_audit(conn) == []
        finally:
            conn.close()
        assert not orphan.exists()
    finally:
        ctx2.close()
    assert ctx2.maintenance is not None and not ctx2.maintenance.running
