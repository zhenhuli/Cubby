from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.storage.audit import AUDIT_ACTIONS, list_audit, record_audit
from cubby_library.storage.db import connect, migrate, transaction


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    connection = connect(db_path)
    yield connection
    connection.close()


def test_audit_actions_cover_documented_actions() -> None:
    expected = {
        "asset.create",
        "asset.update",
        "asset.archive",
        "asset.restore",
        "asset.purge",
        "token.create",
        "token.update",
        "token.reset",
        "token.delete",
        "vocabulary.update",
        "config.update",
    }
    assert expected <= set(AUDIT_ACTIONS)


def test_record_and_list_audit(conn: sqlite3.Connection) -> None:
    with transaction(conn):
        id1 = record_audit(
            conn,
            actor="本机",
            action="asset.create",
            asset_id="as_0123456789ab",
            detail={"caption": "猫", "old": {"tags": ["a"]}},
        )
        id2 = record_audit(
            conn,
            actor="token-A",
            action="asset.update",
            asset_id="as_0123456789ab",
            detail={"fields": ["tags"]},
            ts="2026-12-17T00:00:00Z",
        )
        id3 = record_audit(conn, actor="system", action="vocabulary.update", detail=None)
    assert len({id1, id2, id3}) == 3
    assert id1 < id2 < id3

    entries = list_audit(conn)
    assert [entry.id for entry in entries] == [id3, id2, id1]
    newest, middle, oldest = entries
    assert newest.ts and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", newest.ts)
    assert (newest.actor, newest.action, newest.asset_id, newest.detail) == ("system", "vocabulary.update", None, {})
    assert middle.ts == "2026-12-17T00:00:00Z"
    assert (middle.actor, middle.action, middle.asset_id, middle.detail) == (
        "token-A",
        "asset.update",
        "as_0123456789ab",
        {"fields": ["tags"]},
    )
    assert oldest.actor == "本机"
    assert oldest.detail == {"caption": "猫", "old": {"tags": ["a"]}}

    assert [entry.id for entry in list_audit(conn, action="asset.create")] == [id1]
    assert [entry.id for entry in list_audit(conn, asset_id="as_0123456789ab")] == [id2, id1]
    assert [entry.id for entry in list_audit(conn, actor="token-A")] == [id2]
    assert [entry.id for entry in list_audit(conn, action="asset.update", actor="token-A")] == [id2]
    assert [entry.id for entry in list_audit(conn, action="asset.update", actor="本机")] == []
    assert [entry.id for entry in list_audit(conn, limit=1)] == [id3]
    assert [entry.id for entry in list_audit(conn, limit=1, offset=1)] == [id2]
    assert list_audit(conn, offset=10) == []


def test_record_audit_validation(conn: sqlite3.Connection) -> None:
    for kwargs in (
        {"actor": "  ", "action": "asset.create"},
        {"actor": "本机", "action": ""},
        {"actor": "本机", "action": "asset.create", "asset_id": "  "},
    ):
        with pytest.raises(CubbyError) as excinfo:
            record_audit(conn, **kwargs)
        assert excinfo.value.code == "INVALID_ARGUMENT"

    with pytest.raises(CubbyError) as excinfo:
        record_audit(conn, actor="本机", action="asset.create", detail={"bad": {1, 2}})
    assert excinfo.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError) as excinfo:
        record_audit(conn, actor="本机", action="asset.create", detail={"bad": object()})
    assert excinfo.value.code == "INVALID_ARGUMENT"
    assert list_audit(conn) == []


@pytest.mark.parametrize(
    ("kwargs", "field"), [({"limit": 0}, "limit"), ({"limit": 501}, "limit"), ({"offset": -1}, "offset")]
)
def test_list_audit_argument_validation(conn: sqlite3.Connection, kwargs: dict[str, Any], field: str) -> None:
    with pytest.raises(CubbyError) as excinfo:
        list_audit(conn, **kwargs)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    assert excinfo.value.details["field"] == field


def test_audit_storage_errors_when_table_missing(tmp_path: Path) -> None:
    connection = connect(tmp_path / "raw.db")
    try:
        with pytest.raises(CubbyError) as excinfo:
            record_audit(connection, actor="本机", action="asset.create")
        assert excinfo.value.code == "STORAGE_ERROR"
        with pytest.raises(CubbyError) as excinfo:
            list_audit(connection)
        assert excinfo.value.code == "STORAGE_ERROR"
    finally:
        connection.close()


@pytest.mark.parametrize("detail_json", ["{bad json", "[1, 2]", "null", '"text"'])
def test_list_audit_corrupted_detail(conn: sqlite3.Connection, detail_json: str) -> None:
    conn.execute("DELETE FROM audit_log")
    conn.execute(
        "INSERT INTO audit_log(ts, actor, action, asset_id, detail_json) VALUES(?, ?, ?, ?, ?)",
        ("2026-12-17T00:00:00Z", "本机", "asset.create", None, detail_json),
    )
    with pytest.raises(CubbyError) as excinfo:
        list_audit(conn)
    assert excinfo.value.code == "STORAGE_ERROR"


def test_audit_rolls_back_with_transaction(conn: sqlite3.Connection) -> None:
    with pytest.raises(RuntimeError), transaction(conn):
        record_audit(conn, actor="本机", action="asset.create")
        raise RuntimeError("rollback")
    assert list_audit(conn) == []
