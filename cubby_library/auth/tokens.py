"""多令牌管理服务：创建、改名、改权限、启停、重置与删除，含内置「本机」主人令牌（docs/03 §6.2）。"""

from __future__ import annotations

import re
import secrets
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from cubby_library.auth.principal import HOST_ACTOR
from cubby_library.errors import CubbyError
from cubby_library.storage.audit import record_audit
from cubby_library.storage.db import connect, transaction, utc_now_iso
from cubby_library.storage.tokens import (
    TokenRecord,
    delete_token,
    find_token_by_secret,
    get_host_token,
    get_token_by_id,
    get_token_by_name,
    insert_token,
    list_tokens,
    touch_last_used,
    update_token,
)
from cubby_library.validation.common import field_error, raise_invalid
from cubby_library.validation.normalize import normalize_text

TOKEN_PREFIX = "cb_"
TOKEN_ID_PREFIX = "tok_"
RESERVED_TOKEN_NAME = "本机"
NAME_MAX_LEN = 64
_SECRET_RE = re.compile(r"^cb_[A-Za-z0-9_-]{43}$")
_PERMISSIONS = ("read", "write")


@dataclass(frozen=True)
class TokenPatch:
    name: str | None = None
    permission: str | None = None
    enabled: bool | None = None


def generate_secret() -> str:
    """生成 `cb_` + 32 字节随机 URL-safe 字符串的令牌明文。"""
    return f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"


def generate_token_id() -> str:
    return f"{TOKEN_ID_PREFIX}{secrets.token_hex(6)}"


def is_valid_secret_format(value: str) -> bool:
    return bool(_SECRET_RE.fullmatch(value))


def _validate_name(raw: object, errors: list[dict[str, str]]) -> str | None:
    if not isinstance(raw, str):
        errors.append(field_error("name", "type", "令牌名称必须是字符串", "填写 1–64 字名称"))
        return None
    name = normalize_text(raw)
    if not name:
        errors.append(field_error("name", "required", "令牌名称不能为空", "填写 1–64 字名称"))
        return None
    if len(name) > NAME_MAX_LEN:
        errors.append(field_error("name", "max_length", "令牌名称不能超过 64 字", "缩短名称"))
        return None
    if name == RESERVED_TOKEN_NAME:
        errors.append(field_error("name", "reserved", "令牌名称不能使用保留名称「本机」", "使用其他名称"))
        return None
    return name


def _validate_permission(raw: object, errors: list[dict[str, str]]) -> str | None:
    if raw is None:
        errors.append(field_error("permission", "required", "缺少权限字段", "permission 只能是 read 或 write"))
        return None
    if not isinstance(raw, str) or raw not in _PERMISSIONS:
        errors.append(field_error("permission", "enum", "权限只能是 read 或 write", "只读选 read，读写选 write"))
        return None
    return raw


def _reject_unknown(payload: Mapping[str, object], allowed: frozenset[str], errors: list[dict[str, str]]) -> None:
    for key in payload:
        if key not in allowed:
            errors.append(field_error(str(key), "unknown_field", f"未知字段：{key}", "移除该字段"))


def parse_create_payload(payload: Mapping[str, object]) -> tuple[str, str]:
    errors: list[dict[str, str]] = []
    _reject_unknown(payload, frozenset({"name", "permission"}), errors)
    name: str | None = None
    if "name" in payload:
        name = _validate_name(payload["name"], errors)
    else:
        errors.append(field_error("name", "required", "缺少令牌名称", "填写 1–64 字名称"))
    permission: str | None = None
    if "permission" in payload:
        permission = _validate_permission(payload["permission"], errors)
    else:
        errors.append(field_error("permission", "required", "缺少权限字段", "permission 只能是 read 或 write"))
    if errors or name is None or permission is None:
        raise_invalid(errors, guide="")
    return name, permission


def parse_update_payload(payload: Mapping[str, object]) -> TokenPatch:
    errors: list[dict[str, str]] = []
    _reject_unknown(payload, frozenset({"name", "permission", "enabled"}), errors)
    if not payload:
        errors.append(field_error("$", "required", "至少提供一个可修改字段", "可修改 name/permission/enabled"))
        raise_invalid(errors, guide="")
    name = _validate_name(payload["name"], errors) if "name" in payload else None
    permission = _validate_permission(payload["permission"], errors) if "permission" in payload else None
    enabled: bool | None = None
    if "enabled" in payload:
        raw_enabled = payload["enabled"]
        if not isinstance(raw_enabled, bool):
            errors.append(field_error("enabled", "type", "enabled 必须是布尔值", "使用 true 或 false"))
        else:
            enabled = raw_enabled
    if errors:
        raise_invalid(errors, guide="")
    return TokenPatch(name=name, permission=permission, enabled=enabled)


def _update_changes(current: TokenRecord, patch: TokenPatch) -> dict[str, dict[str, object]]:
    changes: dict[str, dict[str, object]] = {}
    if patch.name is not None and patch.name != current.name:
        changes["name"] = {"old": current.name, "new": patch.name}
    if patch.permission is not None and patch.permission != current.permission:
        changes["permission"] = {"old": current.permission, "new": patch.permission}
    if patch.enabled is not None and patch.enabled != current.enabled:
        changes["enabled"] = {"old": current.enabled, "new": patch.enabled}
    return changes


def _reject_host_mutation(current: TokenRecord) -> None:
    """内置主人令牌不可被普通管理操作修改、停用或删除（仅可重置 secret）。"""
    if current.is_host:
        raise CubbyError(
            "FORBIDDEN",
            "本机内置令牌不可修改或删除",
            hint="本机内置令牌仅支持查看、复制 MCP 配置或重置",
            details={"reason": "host_token"},
        )


class TokenService:
    """令牌管理与令牌认证服务；数据库操作使用短连接，便于多线程请求并发。"""

    def __init__(self, db_path: Path, *, now: Callable[[], str] = utc_now_iso) -> None:
        self._db_path = db_path
        self._now = now

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = connect(self._db_path)
        try:
            yield conn
        finally:
            conn.close()

    def list_tokens(self) -> list[TokenRecord]:
        with self._connection() as conn:
            return list_tokens(conn)

    def get_token(self, token_id: str) -> TokenRecord | None:
        """按 token_id 读取令牌，供仅主机的按需 MCP 配置端点使用。"""
        with self._connection() as conn:
            return get_token_by_id(conn, token_id)

    def get_host_token(self) -> TokenRecord | None:
        """读取内置「本机」主人令牌；不存在时返回 None。"""
        with self._connection() as conn:
            return get_host_token(conn)

    def ensure_host_token(self) -> TokenRecord:
        """确保内置「本机」主人令牌存在：首次启动或升级后自动补建，已存在则原样返回。"""
        existing = self.get_host_token()
        if existing is not None:
            return existing
        stamp = self._now()
        record = TokenRecord(
            token_id=generate_token_id(),
            name=RESERVED_TOKEN_NAME,
            secret=generate_secret(),
            permission="write",
            enabled=True,
            created_at=stamp,
            updated_at=stamp,
            last_used_at=None,
            is_host=True,
        )
        with self._connection() as conn, transaction(conn):
            existing = get_host_token(conn)
            if existing is not None:
                return existing
            try:
                insert_token(conn, record)
            except CubbyError as exc:
                if exc.code != "CONFLICT":
                    raise
                existing = get_host_token(conn)
                if existing is None:
                    raise CubbyError("STORAGE_ERROR", "本机内置令牌初始化失败", hint="检查数据库状态") from exc
                return existing
        return record

    def create(self, payload: Mapping[str, object]) -> TokenRecord:
        name, permission = parse_create_payload(payload)
        with self._connection() as conn, transaction(conn):
            if get_token_by_name(conn, name) is not None:
                raise CubbyError(
                    "CONFLICT",
                    "令牌名称已存在",
                    hint="使用其他名称",
                    details={"field": "name", "reason": "duplicate"},
                )
            stamp = self._now()
            record = TokenRecord(
                token_id=generate_token_id(),
                name=name,
                secret=generate_secret(),
                permission=permission,
                enabled=True,
                created_at=stamp,
                updated_at=stamp,
                last_used_at=None,
            )
            insert_token(conn, record)
            record_audit(
                conn,
                actor=HOST_ACTOR,
                action="token.create",
                detail={
                    "token_id": record.token_id,
                    "name": record.name,
                    "permission": record.permission,
                    "enabled": record.enabled,
                },
            )
        return record

    def update(self, token_id: str, payload: Mapping[str, object]) -> TokenRecord:
        patch = parse_update_payload(payload)
        with self._connection() as conn, transaction(conn):
            current = get_token_by_id(conn, token_id)
            if current is None:
                raise CubbyError("NOT_FOUND", "令牌不存在", details={"token_id": token_id})
            _reject_host_mutation(current)
            new_name = patch.name if patch.name is not None else current.name
            if new_name != current.name:
                existing = get_token_by_name(conn, new_name)
                if existing is not None and existing.token_id != token_id:
                    raise CubbyError(
                        "CONFLICT",
                        "令牌名称已存在",
                        hint="使用其他名称",
                        details={"field": "name", "reason": "duplicate"},
                    )
            updated = replace(
                current,
                name=new_name,
                permission=patch.permission if patch.permission is not None else current.permission,
                enabled=patch.enabled if patch.enabled is not None else current.enabled,
                updated_at=self._now(),
            )
            if not update_token(conn, updated):
                raise CubbyError("NOT_FOUND", "令牌不存在", details={"token_id": token_id})
            record_audit(
                conn,
                actor=HOST_ACTOR,
                action="token.update",
                detail={"token_id": token_id, "name": updated.name, "changes": _update_changes(current, patch)},
            )
        return updated

    def reset(self, token_id: str) -> TokenRecord:
        with self._connection() as conn, transaction(conn):
            current = get_token_by_id(conn, token_id)
            if current is None:
                raise CubbyError("NOT_FOUND", "令牌不存在", details={"token_id": token_id})
            updated = replace(current, secret=generate_secret(), updated_at=self._now())
            if not update_token(conn, updated):
                raise CubbyError("NOT_FOUND", "令牌不存在", details={"token_id": token_id})
            record_audit(
                conn,
                actor=HOST_ACTOR,
                action="token.reset",
                detail={"token_id": token_id, "name": current.name},
            )
        return updated

    def delete(self, token_id: str) -> None:
        with self._connection() as conn, transaction(conn):
            current = get_token_by_id(conn, token_id)
            if current is None:
                raise CubbyError("NOT_FOUND", "令牌不存在", details={"token_id": token_id})
            _reject_host_mutation(current)
            delete_token(conn, token_id)
            record_audit(
                conn,
                actor=HOST_ACTOR,
                action="token.delete",
                detail={"token_id": token_id, "name": current.name, "permission": current.permission},
            )

    def get_active(self, token_id: str) -> TokenRecord | None:
        """按 token_id 读取启用中的令牌；停用或删除立即返回 None。"""
        with self._connection() as conn:
            record = get_token_by_id(conn, token_id)
        if record is None or not record.enabled:
            return None
        return record

    def authenticate_secret(self, secret: str, *, touch: bool = True) -> TokenRecord | None:
        """校验令牌明文（常量时间比较）；错误、停用均返回 None，成功时刷新最近使用时间。"""
        if not isinstance(secret, str) or not is_valid_secret_format(secret):
            return None
        with self._connection() as conn:
            record = find_token_by_secret(conn, secret)
            if record is None or not record.enabled:
                return None
            if touch:
                stamp = self._now()
                with transaction(conn):
                    touch_last_used(conn, record.token_id, stamp)
                record = replace(record, last_used_at=stamp)
        return record
