"""API 令牌表的 SQL 存取（docs/03 §4、§6）。"""

from __future__ import annotations

import hmac
import sqlite3
from dataclasses import dataclass

from cubby_library.errors import CubbyError

_COLUMNS = "token_id, name, secret, permission, enabled, created_at, updated_at, last_used_at, is_host"


@dataclass(frozen=True)
class TokenRecord:
    """api_tokens 表的一行；secret 为明文令牌，仅在数据库与本机管理接口中使用。

    `is_host=True` 表示内置「本机」主人令牌（全局唯一，不可停用/删除/改名/降权）。
    """

    token_id: str
    name: str
    secret: str
    permission: str
    enabled: bool
    created_at: str
    updated_at: str
    last_used_at: str | None
    is_host: bool = False


def _storage_error(message: str) -> CubbyError:
    return CubbyError("STORAGE_ERROR", message, hint="检查数据库状态")


def _row_to_token(row: sqlite3.Row) -> TokenRecord:
    raw_last = row["last_used_at"]
    return TokenRecord(
        token_id=str(row["token_id"]),
        name=str(row["name"]),
        secret=str(row["secret"]),
        permission=str(row["permission"]),
        enabled=bool(row["enabled"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        last_used_at=str(raw_last) if raw_last is not None else None,
        is_host=bool(row["is_host"]),
    )


def list_tokens(conn: sqlite3.Connection) -> list[TokenRecord]:
    """返回全部令牌：内置「本机」主人令牌恒排首位，其余按创建时间与 token_id 升序（仅本机管理页使用）。"""
    try:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM api_tokens ORDER BY is_host DESC, created_at ASC, token_id ASC"
        ).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取令牌列表失败") from exc
    return [_row_to_token(row) for row in rows]


def get_token_by_id(conn: sqlite3.Connection, token_id: str) -> TokenRecord | None:
    try:
        row = conn.execute(f"SELECT {_COLUMNS} FROM api_tokens WHERE token_id=?", (token_id,)).fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("读取令牌失败") from exc
    return _row_to_token(row) if row is not None else None


def get_token_by_name(conn: sqlite3.Connection, name: str) -> TokenRecord | None:
    try:
        row = conn.execute(f"SELECT {_COLUMNS} FROM api_tokens WHERE name=?", (name,)).fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("读取令牌失败") from exc
    return _row_to_token(row) if row is not None else None


def get_host_token(conn: sqlite3.Connection) -> TokenRecord | None:
    """读取内置「本机」主人令牌（最多一条）。"""
    try:
        row = conn.execute(f"SELECT {_COLUMNS} FROM api_tokens WHERE is_host = 1").fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("读取主人令牌失败") from exc
    return _row_to_token(row) if row is not None else None


def find_token_by_secret(conn: sqlite3.Connection, secret: str) -> TokenRecord | None:
    """按令牌明文查找；逐条常量时间比较，避免通过耗时区分命中位置。"""
    try:
        rows = conn.execute(f"SELECT {_COLUMNS} FROM api_tokens").fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("校验令牌失败") from exc
    candidate = secret.encode("utf-8")
    match: TokenRecord | None = None
    for row in rows:
        record = _row_to_token(row)
        if hmac.compare_digest(record.secret.encode("utf-8"), candidate):
            match = record
    return match


def insert_token(conn: sqlite3.Connection, record: TokenRecord) -> None:
    """插入令牌；名称冲突返回 CONFLICT（不返回令牌明文）。"""
    try:
        conn.execute(
            f"INSERT INTO api_tokens({_COLUMNS}) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.token_id,
                record.name,
                record.secret,
                record.permission,
                int(record.enabled),
                record.created_at,
                record.updated_at,
                record.last_used_at,
                int(record.is_host),
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise CubbyError("CONFLICT", "令牌名称已存在", hint="使用其他名称") from exc
    except sqlite3.Error as exc:
        raise _storage_error("写入令牌失败") from exc


def update_token(conn: sqlite3.Connection, record: TokenRecord) -> bool:
    """整行更新可写字段（不含 created_at）；返回是否命中记录。"""
    try:
        cursor = conn.execute(
            "UPDATE api_tokens SET name=?, secret=?, permission=?, enabled=?, updated_at=?, last_used_at=?, "
            "is_host=? WHERE token_id=?",
            (
                record.name,
                record.secret,
                record.permission,
                int(record.enabled),
                record.updated_at,
                record.last_used_at,
                int(record.is_host),
                record.token_id,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise CubbyError("CONFLICT", "令牌名称已存在", hint="使用其他名称") from exc
    except sqlite3.Error as exc:
        raise _storage_error("更新令牌失败") from exc
    return cursor.rowcount > 0


def touch_last_used(conn: sqlite3.Connection, token_id: str, ts: str) -> None:
    """刷新最近使用时间；令牌已删除时忽略。"""
    try:
        conn.execute("UPDATE api_tokens SET last_used_at=? WHERE token_id=?", (ts, token_id))
    except sqlite3.Error as exc:
        raise _storage_error("更新令牌使用时间失败") from exc


def delete_token(conn: sqlite3.Connection, token_id: str) -> bool:
    try:
        cursor = conn.execute("DELETE FROM api_tokens WHERE token_id=?", (token_id,))
    except sqlite3.Error as exc:
        raise _storage_error("删除令牌失败") from exc
    return cursor.rowcount > 0
