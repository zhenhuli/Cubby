"""用量事件写入与读取（docs/06 §5、docs/03 §4）。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cubby_library.errors import CubbyError
from cubby_library.storage.db import utc_now_iso

USAGE_EVENT_TYPES: tuple[str, ...] = ("search", "ingest", "download")


@dataclass(frozen=True)
class UsageEvent:
    id: int
    ts: str
    event_type: str
    asset_id: str | None
    query: str | None
    actor: str
    meta: dict[str, Any]


def record_usage(
    conn: sqlite3.Connection,
    event_type: str,
    *,
    asset_id: str | None = None,
    query: str | None = None,
    actor: str = "",
    meta: Mapping[str, Any] | None = None,
    ts: str | None = None,
) -> int:
    """在调用方连接（可处于事务中）写入一条用量事件。"""
    if event_type not in USAGE_EVENT_TYPES:
        raise CubbyError("INVALID_ARGUMENT", "用量事件类型非法", details={"field": "event_type"})
    payload = dict(meta) if meta is not None else {}
    try:
        meta_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise CubbyError("INVALID_ARGUMENT", "用量 meta 无法序列化为 JSON") from exc
    try:
        cursor = conn.execute(
            "INSERT INTO usage_events(ts, event_type, asset_id, query, actor, meta_json) VALUES(?, ?, ?, ?, ?, ?)",
            (ts or utc_now_iso(), event_type, asset_id, query, actor, meta_json),
        )
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "写入用量事件失败", hint="检查数据库状态") from exc
    return int(cursor.lastrowid or 0)


def _row_to_event(row: sqlite3.Row) -> UsageEvent:
    try:
        meta = json.loads(str(row["meta_json"]))
    except json.JSONDecodeError as exc:
        raise CubbyError("STORAGE_ERROR", "用量事件 meta_json 损坏", hint="检查数据库完整性") from exc
    if not isinstance(meta, dict):
        raise CubbyError("STORAGE_ERROR", "用量事件 meta_json 必须是对象", hint="检查数据库完整性")
    return UsageEvent(
        id=int(row["id"]),
        ts=str(row["ts"]),
        event_type=str(row["event_type"]),
        asset_id=str(row["asset_id"]) if row["asset_id"] is not None else None,
        query=str(row["query"]) if row["query"] is not None else None,
        actor=str(row["actor"]),
        meta=dict(meta),
    )


def count_usage_by_asset(conn: sqlite3.Connection) -> dict[str, int]:
    """统计每个资产的使用次数（仅下载事件，供重排 usage 特征；入库不算使用）。"""
    try:
        rows = conn.execute(
            "SELECT asset_id, COUNT(*) AS total FROM usage_events "
            "WHERE asset_id IS NOT NULL AND event_type = 'download' GROUP BY asset_id"
        ).fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "统计资产使用次数失败", hint="检查数据库状态") from exc
    return {str(row["asset_id"]): int(row["total"]) for row in rows}


def list_usage_events(conn: sqlite3.Connection, *, since: str | None = None) -> list[UsageEvent]:
    """按时间升序返回用量事件，可按起始时间过滤。"""
    params: list[object] = []
    where = ""
    if since is not None:
        where = " WHERE ts>=?"
        params.append(since)
    try:
        rows = conn.execute(
            f"SELECT id, ts, event_type, asset_id, query, actor, meta_json FROM usage_events{where} ORDER BY id ASC",
            params,
        ).fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "读取用量事件失败", hint="检查数据库状态") from exc
    return [_row_to_event(row) for row in rows]
