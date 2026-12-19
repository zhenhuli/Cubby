from __future__ import annotations

import json
from pathlib import Path

import pytest

from cubby_library.auth.tokens import (
    RESERVED_TOKEN_NAME,
    TokenService,
    generate_secret,
    generate_token_id,
    is_valid_secret_format,
)
from cubby_library.errors import CubbyError
from cubby_library.storage.audit import list_audit
from cubby_library.storage.db import connect, migrate, transaction
from cubby_library.storage.tokens import (
    TokenRecord,
    delete_token,
    find_token_by_secret,
    get_token_by_id,
    get_token_by_name,
    insert_token,
    list_tokens,
    touch_last_used,
    update_token,
)


def _service(tmp_path: Path, stamps: list[str] | None = None) -> TokenService:
    db_path = tmp_path / "data" / "library.db"
    migrate(db_path)
    if stamps is None:
        return TokenService(db_path)
    iterator = iter(stamps)
    return TokenService(db_path, now=lambda: next(iterator))


def _record(token_id: str = "tok_000000000001", name: str = "甲") -> TokenRecord:
    return TokenRecord(
        token_id=token_id,
        name=name,
        secret="cb_" + "a" * 43,
        permission="read",
        enabled=True,
        created_at="2026-12-17T00:00:00Z",
        updated_at="2026-12-17T00:00:00Z",
        last_used_at=None,
    )


def test_storage_token_crud(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        first = _record()
        insert_token(conn, first)
        with pytest.raises(CubbyError) as excinfo:
            insert_token(conn, _record(token_id="tok_000000000002", name="甲"))
        assert excinfo.value.code == "CONFLICT"

        second = TokenRecord(
            token_id="tok_000000000002",
            name="乙",
            secret="cb_" + "b" * 43,
            permission="write",
            enabled=False,
            created_at="2026-12-18T00:00:00Z",
            updated_at="2026-12-18T00:00:00Z",
            last_used_at="2026-12-19T00:00:00Z",
        )
        insert_token(conn, second)
        assert [item.token_id for item in list_tokens(conn)] == [first.token_id, second.token_id]
        assert get_token_by_id(conn, first.token_id) == first
        assert get_token_by_id(conn, "tok_missing") is None
        assert get_token_by_name(conn, "乙") == second
        assert get_token_by_name(conn, "missing") is None
        assert find_token_by_secret(conn, first.secret) == first
        assert find_token_by_secret(conn, "cb_" + "z" * 43) is None
        assert find_token_by_secret(conn, "非ASCII") is None

        updated = TokenRecord(
            token_id=first.token_id,
            name="甲改",
            secret="cb_" + "c" * 43,
            permission="write",
            enabled=False,
            created_at=first.created_at,
            updated_at="2026-12-20T00:00:00Z",
            last_used_at="2026-12-20T00:00:00Z",
        )
        assert update_token(conn, updated) is True
        assert get_token_by_id(conn, first.token_id) == updated
        assert update_token(conn, _record(token_id="tok_missing", name="不存在")) is False
        touch_last_used(conn, first.token_id, "2026-12-21T00:00:00Z")
        touched = get_token_by_id(conn, first.token_id)
        assert touched is not None and touched.last_used_at == "2026-12-21T00:00:00Z"
        touch_last_used(conn, "tok_missing", "2026-12-21T00:00:00Z")
        assert delete_token(conn, second.token_id) is True
        assert delete_token(conn, second.token_id) is False
        assert [item.token_id for item in list_tokens(conn)] == [first.token_id]
    finally:
        conn.close()


def test_list_tokens_puts_host_token_first_when_created_in_same_second(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        stamp = "2026-12-19T00:00:00Z"
        normal = TokenRecord(
            token_id="tok_000000000000",
            name="甲",
            secret="cb_" + "a" * 43,
            permission="write",
            enabled=True,
            created_at=stamp,
            updated_at=stamp,
            last_used_at=None,
        )
        host = TokenRecord(
            token_id="tok_ffffffffffff",
            name="本机",
            secret="cb_" + "h" * 43,
            permission="write",
            enabled=True,
            created_at=stamp,
            updated_at=stamp,
            last_used_at=None,
            is_host=True,
        )
        insert_token(conn, normal)
        insert_token(conn, host)
        assert [item.token_id for item in list_tokens(conn)] == [host.token_id, normal.token_id]
    finally:
        conn.close()


def test_storage_token_error_mapping(tmp_path: Path) -> None:
    class BrokenConn:
        def execute(self, *args: object, **kwargs: object) -> object:
            import sqlite3

            raise sqlite3.OperationalError("broken")

    for func, args in (
        (list_tokens, ()),
        (get_token_by_id, ("tok_1",)),
        (get_token_by_name, ("甲",)),
        (find_token_by_secret, ("cb_x",)),
        (insert_token, (_record(),)),
        (update_token, (_record(),)),
        (touch_last_used, ("tok_1", "2026-12-17T00:00:00Z")),
        (delete_token, ("tok_1",)),
    ):
        with pytest.raises(CubbyError) as excinfo:
            func(BrokenConn(), *args)  # type: ignore[arg-type]
        assert excinfo.value.code == "STORAGE_ERROR"


def test_generators_and_secret_format() -> None:
    secrets = {generate_secret() for _ in range(5)}
    assert len(secrets) == 5
    assert all(item.startswith("cb_") and is_valid_secret_format(item) for item in secrets)
    ids = {generate_token_id() for _ in range(5)}
    assert len(ids) == 5
    assert all(item.startswith("tok_") and len(item) == 16 for item in ids)
    for bad in ("", "cb_", "cb_" + "a" * 42, "cb_" + "a" * 44, "xx_" + "a" * 43, "cb_" + "＋" * 43):
        assert is_valid_secret_format(bad) is False


def test_service_create_list_update_reset_delete_and_audit(tmp_path: Path) -> None:
    stamps = [
        "2026-12-17T00:00:00Z",
        "2026-12-17T00:00:01Z",
        "2026-12-17T00:00:02Z",
        "2026-12-17T00:00:03Z",
        "2026-12-17T00:00:04Z",
        "2026-12-17T00:00:05Z",
        "2026-12-17T00:00:06Z",
        "2026-12-17T00:00:07Z",
        "2026-12-17T00:00:08Z",
    ]
    service = _service(tmp_path, stamps)
    created = service.create({"name": "  编辑  甲  ", "permission": "write"})
    assert created.name == "编辑 甲"
    assert created.enabled is True
    assert created.permission == "write"
    assert created.created_at == "2026-12-17T00:00:00Z"
    assert created.updated_at == "2026-12-17T00:00:00Z"
    assert created.last_used_at is None
    assert is_valid_secret_format(created.secret)
    assert service.list_tokens() == [created]

    with pytest.raises(CubbyError) as excinfo:
        service.create({"name": "编辑 甲", "permission": "read"})
    assert excinfo.value.code == "CONFLICT"
    assert excinfo.value.details["field"] == "name"

    updated = service.update(created.token_id, {"name": "编辑 乙", "permission": "read", "enabled": False})
    assert updated.name == "编辑 乙"
    assert updated.permission == "read"
    assert updated.enabled is False
    assert updated.secret == created.secret
    assert updated.updated_at == "2026-12-17T00:00:01Z"
    same = service.update(created.token_id, {"enabled": False})
    assert same.updated_at == "2026-12-17T00:00:02Z"

    reset = service.reset(created.token_id)
    assert reset.secret != created.secret
    assert is_valid_secret_format(reset.secret)
    assert reset.updated_at == "2026-12-17T00:00:03Z"

    service.delete(created.token_id)
    assert service.list_tokens() == []
    assert service.get_active(created.token_id) is None

    with pytest.raises(CubbyError) as excinfo:
        service.update(created.token_id, {"name": "x"})
    assert excinfo.value.code == "NOT_FOUND"
    with pytest.raises(CubbyError) as excinfo:
        service.reset(created.token_id)
    assert excinfo.value.code == "NOT_FOUND"
    with pytest.raises(CubbyError) as excinfo:
        service.delete(created.token_id)
    assert excinfo.value.code == "NOT_FOUND"

    conn = connect(tmp_path / "data" / "library.db")
    try:
        entries = list_audit(conn, limit=100)
    finally:
        conn.close()
    actions = [entry.action for entry in reversed(entries)]
    assert actions == ["token.create", "token.update", "token.update", "token.reset", "token.delete"]
    assert all(entry.actor == "本机" for entry in entries)
    serialized = json.dumps([entry.detail for entry in entries], ensure_ascii=False)
    assert created.secret not in serialized
    assert reset.secret not in serialized
    assert "secret" not in serialized


def test_service_validation_errors(tmp_path: Path) -> None:
    service = _service(tmp_path)
    bad_create_cases = [
        ({"name": "甲", "permission": "read", "extra": 1}, "extra", "unknown_field"),
        ({}, "name", "required"),
        ({"name": 123, "permission": "read"}, "name", "type"),
        ({"name": "   ", "permission": "read"}, "name", "required"),
        ({"name": "x" * 65, "permission": "read"}, "name", "max_length"),
        ({"name": RESERVED_TOKEN_NAME, "permission": "read"}, "name", "reserved"),
        ({"name": "  本机  ", "permission": "read"}, "name", "reserved"),
        ({"name": "甲"}, "permission", "required"),
        ({"name": "甲", "permission": "admin"}, "permission", "enum"),
        ({"name": "甲", "permission": 1}, "permission", "enum"),
    ]
    for payload, field, code in bad_create_cases:
        with pytest.raises(CubbyError) as excinfo:
            service.create(payload)
        assert excinfo.value.code == "INVALID_ARGUMENT"
        errors = excinfo.value.details["errors"]
        assert any(item["field"] == field and item["code"] == code for item in errors)

    created = service.create({"name": "甲", "permission": "read"})
    other = service.create({"name": "乙", "permission": "write"})
    bad_update_cases = [
        ({}, "$", "required"),
        ({"unknown": 1}, "unknown", "unknown_field"),
        ({"name": None}, "name", "type"),
        ({"permission": "owner"}, "permission", "enum"),
        ({"enabled": "yes"}, "enabled", "type"),
    ]
    for payload, field, code in bad_update_cases:
        with pytest.raises(CubbyError) as excinfo:
            service.update(created.token_id, payload)
        assert excinfo.value.code == "INVALID_ARGUMENT"
        errors = excinfo.value.details["errors"]
        assert any(item["field"] == field and item["code"] == code for item in errors)
    with pytest.raises(CubbyError) as excinfo:
        service.update(created.token_id, {"name": "乙"})
    assert excinfo.value.code == "CONFLICT"
    # 改成自己当前名称不冲突
    assert service.update(created.token_id, {"name": "甲"}).name == "甲"
    assert service.update(other.token_id, {"permission": "read"}).permission == "read"


def test_service_authenticate_and_active_status(tmp_path: Path) -> None:
    stamps = [
        "2026-12-17T00:00:00Z",
        "2026-12-17T00:00:10Z",
        "2026-12-17T00:00:20Z",
        "2026-12-17T00:00:30Z",
        "2026-12-17T00:00:40Z",
    ]
    service = _service(tmp_path, stamps)
    created = service.create({"name": "甲", "permission": "read"})
    assert service.authenticate_secret("bad") is None
    assert service.authenticate_secret("cb_" + "z" * 43) is None
    assert service.authenticate_secret(created.secret) is not None
    touched = service.get_active(created.token_id)
    assert touched is not None
    assert touched.last_used_at == "2026-12-17T00:00:10Z"

    disabled = service.update(created.token_id, {"enabled": False})
    assert disabled.enabled is False
    assert service.get_active(created.token_id) is None
    assert service.authenticate_secret(created.secret) is None
    assert service.authenticate_secret(created.secret, touch=False) is None

    service.update(created.token_id, {"enabled": True})
    untouched = service.authenticate_secret(created.secret, touch=False)
    assert untouched is not None and untouched.last_used_at == "2026-12-17T00:00:10Z"
    assert service.get_active("tok_missing") is None


def test_service_update_handles_missing_between_fetch_and_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(tmp_path)
    created = service.create({"name": "甲", "permission": "read"})
    import cubby_library.auth.tokens as tokens_module

    original = tokens_module.update_token
    monkeypatch.setattr(tokens_module, "update_token", lambda conn, record: False)
    with pytest.raises(CubbyError) as excinfo:
        service.update(created.token_id, {"name": "乙"})
    assert excinfo.value.code == "NOT_FOUND"
    with pytest.raises(CubbyError) as excinfo:
        service.reset(created.token_id)
    assert excinfo.value.code == "NOT_FOUND"
    monkeypatch.setattr(tokens_module, "update_token", original)


def test_service_create_insert_conflict_race(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(tmp_path)
    existing = service.create({"name": "重复", "permission": "read"})
    import cubby_library.auth.tokens as tokens_module

    monkeypatch.setattr(tokens_module, "get_token_by_name", lambda conn, name: None)
    with pytest.raises(CubbyError) as excinfo:
        service.create({"name": "重复", "permission": "write"})
    assert excinfo.value.code == "CONFLICT"
    conn = connect(tmp_path / "data" / "library.db")
    try:
        with transaction(conn):
            count = conn.execute("SELECT count(*) AS c FROM api_tokens").fetchone()["c"]
        assert count == 1
        rows = conn.execute("SELECT token_id, permission FROM api_tokens").fetchall()
        assert [(row["token_id"], row["permission"]) for row in rows] == [(existing.token_id, "read")]
    finally:
        conn.close()
