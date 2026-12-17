"""审计日志基础：统一写入与查询（docs/06 §4、docs/03 §4）。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cubby_library.errors import CubbyError
from cubby_library.storage.db import utc_now_iso

AUDIT_ACTIONS: tuple[str, ...] = (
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
)


@dataclass(frozen=True)
class AuditEntry:
    id: int
    ts: str
    actor: str
    action: str
    asset_id: str | None
    detail: dict[str, Any]


def _require_text(value: str, field: str) -> str:
    text = value.strip()
    if not text:
        raise CubbyError("INVALID_ARGUMENT", f"审计字段不能为空：{field}", details={"field": field, "code": "required"})
    return text


def record_audit(
    conn: sqlite3.Connection,
    *,
    actor: str,
    action: str,
    asset_id: str | None = None,
    detail: Mapping[str, Any] | None = None,
    ts: str | None = None,
) -> int:
    """在调用方连接（可处于事务中）写入一条只追加审计记录，返回记录 id。"""
    clean_actor = _require_text(actor, "actor")
    clean_action = _require_text(action, "action")
    clean_asset = _require_text(asset_id, "asset_id") if asset_id is not None else None
    payload = dict(detail) if detail is not None else {}
    try:
        detail_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise CubbyError("INVALID_ARGUMENT", "审计 detail 无法序列化为 JSON", details={"field": "detail"}) from exc
    try:
        cursor = conn.execute(
            "INSERT INTO audit_log(ts, actor, action, asset_id, detail_json) VALUES(?, ?, ?, ?, ?)",
            (ts or utc_now_iso(), clean_actor, clean_action, clean_asset, detail_json),
        )
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "写入审计日志失败", hint="检查数据库状态") from exc
    return int(cursor.lastrowid or 0)


def _row_to_entry(row: sqlite3.Row) -> AuditEntry:
    raw_detail = str(row["detail_json"])
    try:
        detail = json.loads(raw_detail)
    except json.JSONDecodeError as exc:
        raise CubbyError("STORAGE_ERROR", "审计日志 detail_json 损坏", hint="检查数据库完整性") from exc
    if not isinstance(detail, dict):
        raise CubbyError("STORAGE_ERROR", "审计日志 detail_json 必须是对象", hint="检查数据库完整性")
    raw_asset = row["asset_id"]
    return AuditEntry(
        id=int(row["id"]),
        ts=str(row["ts"]),
        actor=str(row["actor"]),
        action=str(row["action"]),
        asset_id=str(raw_asset) if raw_asset is not None else None,
        detail=dict(detail),
    )


def _audit_filter(
    header: str,
    action: str | None,
    asset_id: str | None,
    actor: str | None,
    since: str | None = None,
    until: str | None = None,
) -> tuple[str, list[object]]:
    conditions: list[str] = []
    params: list[object] = []
    for column, value in (("action", action), ("asset_id", asset_id), ("actor", actor)):
        if value is not None:
            conditions.append(f"{column}=?")
            params.append(value)
    if since is not None:
        conditions.append("ts>=?")
        params.append(since)
    if until is not None:
        conditions.append("ts<=?")
        params.append(until)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    return f"{header}{where}", params


def list_audit(
    conn: sqlite3.Connection,
    *,
    limit: int = 50,
    offset: int = 0,
    action: str | None = None,
    asset_id: str | None = None,
    actor: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[AuditEntry]:
    """按 id 倒序查询审计记录，可按 action / asset_id / actor / 时间范围过滤。"""
    if limit < 1 or limit > 500:
        raise CubbyError("INVALID_ARGUMENT", "limit 必须在 1–500 之间", details={"field": "limit", "code": "range"})
    if offset < 0:
        raise CubbyError("INVALID_ARGUMENT", "offset 不能为负数", details={"field": "offset", "code": "range"})
    header = "SELECT id, ts, actor, action, asset_id, detail_json FROM audit_log"
    sql, params = _audit_filter(header, action, asset_id, actor, since, until)
    sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "读取审计日志失败", hint="检查数据库状态") from exc
    return [_row_to_entry(row) for row in rows]


def count_audit(
    conn: sqlite3.Connection,
    *,
    action: str | None = None,
    asset_id: str | None = None,
    actor: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> int:
    """统计符合条件的审计记录总数。"""
    sql, params = _audit_filter("SELECT COUNT(*) AS total FROM audit_log", action, asset_id, actor, since, until)
    try:
        row = conn.execute(sql, params).fetchone()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "统计审计日志失败", hint="检查数据库状态") from exc
    return int(row["total"]) if row is not None else 0
