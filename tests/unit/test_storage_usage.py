from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from cubby_library.storage.db import connect, migrate, transaction
from cubby_library.storage.usage import count_usage_by_asset, list_usage_events, record_usage


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    connection = connect(db_path)
    yield connection
    connection.close()


def test_count_usage_by_asset_counts_downloads_only(conn: sqlite3.Connection) -> None:
    """回归：入库（ingest）不算使用次数，避免所有资产的 usage 基线被抬高为 1。"""
    with transaction(conn):
        record_usage(conn, "ingest", asset_id="as_000000000001", actor="本机", meta={"media_type": "image"})
        record_usage(conn, "ingest", asset_id="as_000000000002", actor="本机", meta={"media_type": "video"})
        record_usage(conn, "download", asset_id="as_000000000001", actor="本机", meta={"variant": "original"})
        record_usage(conn, "search", query="测试", actor="本机", meta={"total": 1})
        record_usage(conn, "download", asset_id="as_000000000001", actor="本机", meta={"variant": "preview"})
    assert count_usage_by_asset(conn) == {"as_000000000001": 2}


def test_list_usage_events_filters_since(conn: sqlite3.Connection) -> None:
    with transaction(conn):
        record_usage(conn, "search", query="旧", actor="本机", ts="2026-01-01T00:00:00Z")
        record_usage(conn, "search", query="新", actor="本机", ts="2026-12-01T00:00:00Z")
    events = list_usage_events(conn, since="2026-06-01T00:00:00Z")
    assert [event.query for event in events] == ["新"]
