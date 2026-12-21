from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from cubby_library.errors import CubbyError
from cubby_library.interfaces import cli
from cubby_library.services.backup import create_backup, restore_backup
from cubby_library.storage import backup as storage_backup
from cubby_library.storage.assets import AssetRow, insert_asset_row
from cubby_library.storage.backup import inspect_database, snapshot_database
from cubby_library.storage.backup_manifest import (
    BACKUP_FORMAT,
    BACKUP_FORMAT_VERSION,
    DB_NAME,
    _parse_manifest,
    load_manifest,
)
from cubby_library.storage.db import SCHEMA_VERSION, connect, migrate
from cubby_library.storage.objects import ObjectStore
from tests.helpers import make_home, sha256_hex


def _seed_home(tmp_path: Path, *, with_asset: bool = True) -> tuple[Path, bytes]:
    home = make_home(tmp_path)
    db_path = home / "data" / "library.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    migrate(db_path)
    data = b"fake-png-object-for-backup"
    if not with_asset:
        return home, data
    key = "images/2026/12/aaaaaaaaaaaa.png"
    ObjectStore(home / "data" / "objects").write_bytes(key, data)
    row = AssetRow(
        asset_id="as_backup000001",
        asset_key=key,
        file_hash=sha256_hex(data),
        media_type="image",
        category="",
        caption="备份测试图片",
        description="这是一段足够长的素材描述，用于备份恢复测试。",
        extra_keywords=[],
        attributes={},
        transcript="",
        technical={},
        preview_key=None,
        proxy_key=None,
        status="active",
        revision=1,
        owner="本机",
        batch_id="",
        created_at="2026-12-21T00:00:00Z",
        updated_at="2026-12-21T00:00:00Z",
        archived_at=None,
    )
    conn = connect(db_path)
    try:
        insert_asset_row(conn, row)
    finally:
        conn.close()
    return home, data


def test_backup_and_restore_roundtrip(tmp_path: Path) -> None:
    home, data = _seed_home(tmp_path)
    archive = tmp_path / "out" / "cubby.zip"
    result = create_backup(home, archive)
    assert result.archive == archive.resolve()
    assert result.asset_count == 1 and result.object_count == 1 and result.schema_version == SCHEMA_VERSION
    assert archive.is_file() and result.size_bytes == archive.stat().st_size
    with zipfile.ZipFile(archive) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["format"] == "cubby-backup" and manifest["format_version"] == 1
        assert [item["path"] for item in manifest["files"]] == ["library.db", "objects/images/2026/12/aaaaaaaaaaaa.png"]

    target = tmp_path / "restored"
    restored = restore_backup(archive, target)
    assert restored.home == target.resolve()
    assert restored.asset_count == 1 and restored.object_count == 1 and restored.schema_version == SCHEMA_VERSION
    assert ObjectStore(target / "data" / "objects").read_bytes("images/2026/12/aaaaaaaaaaaa.png") == data
    snapshot = inspect_database(target / "data" / "library.db")
    assert snapshot.asset_count == 1 and snapshot.object_keys == ("images/2026/12/aaaaaaaaaaaa.png",)


def test_backup_default_path_and_conflict(tmp_path: Path) -> None:
    home, _ = _seed_home(tmp_path)
    result = create_backup(home)
    assert result.archive.parent == (home / "data" / "backups").resolve()
    assert result.archive.name.startswith("cubby-backup-") and result.archive.is_file()
    with pytest.raises(CubbyError) as excinfo:
        create_backup(home, result.archive)
    assert excinfo.value.code == "CONFLICT"
    folder = tmp_path / "folder.zip"
    folder.mkdir()
    with pytest.raises(CubbyError) as excinfo2:
        create_backup(home, folder)
    assert excinfo2.value.code == "INVALID_ARGUMENT"


def test_backup_requires_initialized_db_and_all_objects(tmp_path: Path) -> None:
    empty_home = make_home(tmp_path / "empty")
    with pytest.raises(CubbyError) as excinfo:
        create_backup(empty_home)
    assert excinfo.value.code == "NOT_FOUND"

    home, _ = _seed_home(tmp_path / "seeded")
    ObjectStore(home / "data" / "objects").delete("images/2026/12/aaaaaaaaaaaa.png")
    archive = tmp_path / "out" / "missing.zip"
    with pytest.raises(CubbyError) as excinfo2:
        create_backup(home, archive)
    assert excinfo2.value.code == "STORAGE_ERROR"
    assert not archive.exists() and not list(archive.parent.glob("*.part"))


def test_backup_and_restore_with_no_objects(tmp_path: Path) -> None:
    home, _ = _seed_home(tmp_path, with_asset=False)
    archive = tmp_path / "empty.zip"
    result = create_backup(home, archive)
    assert result.asset_count == 0 and result.object_count == 0
    restored = restore_backup(archive, tmp_path / "restored-empty")
    assert restored.asset_count == 0 and restored.object_count == 0
    assert (tmp_path / "restored-empty" / "data" / "objects").is_dir()


def test_restore_rejects_non_empty_target_and_bad_archive(tmp_path: Path) -> None:
    home, _ = _seed_home(tmp_path)
    archive = tmp_path / "cubby.zip"
    create_backup(home, archive)
    with pytest.raises(CubbyError) as excinfo:
        restore_backup(archive, home)
    assert excinfo.value.code == "CONFLICT"

    target = tmp_path / "existing-objects"
    (target / "data" / "objects").mkdir(parents=True)
    (target / "data" / "objects" / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo2:
        restore_backup(archive, target)
    assert excinfo2.value.code == "CONFLICT"

    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    with pytest.raises(CubbyError) as excinfo3:
        restore_backup(broken, tmp_path / "new-target")
    assert excinfo3.value.code == "INVALID_ARGUMENT"


def _rewrite_archive(source: Path, target: Path, mutate: object) -> None:
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            assert callable(mutate)
            data = mutate(info.filename, data)
            if data is not None:
                dst.writestr(info, data)


def test_restore_detects_tampering_and_unsafe_paths(tmp_path: Path) -> None:
    home, _ = _seed_home(tmp_path)
    archive = tmp_path / "cubby.zip"
    create_backup(home, archive)

    tampered = tmp_path / "tampered.zip"
    _rewrite_archive(
        archive,
        tampered,
        lambda name, data: b"changed" if name == "objects/images/2026/12/aaaaaaaaaaaa.png" else data,
    )
    with pytest.raises(CubbyError) as excinfo:
        restore_backup(tampered, tmp_path / "target-tampered")
    assert excinfo.value.code == "INVALID_ARGUMENT"
    assert not (tmp_path / "target-tampered" / "data" / "library.db").exists()

    unsafe = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(unsafe, "w") as zf:
        zf.writestr("../evil.txt", b"evil")
    with pytest.raises(CubbyError) as excinfo2:
        restore_backup(unsafe, tmp_path / "target-unsafe")
    assert excinfo2.value.code == "INVALID_ARGUMENT"
    assert not (tmp_path / "evil.txt").exists()


def test_cli_backup_and_restore_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home, _ = _seed_home(tmp_path)
    archive = tmp_path / "cli.zip"
    assert cli.main(["backup", "--home", str(home), "-o", str(archive), "--json"]) == 0
    backup_payload = json.loads(capsys.readouterr().out)
    assert backup_payload["archive"] == str(archive.resolve()) and backup_payload["asset_count"] == 1

    target = tmp_path / "cli-restored"
    assert cli.main(["restore", str(archive), "--home", str(target), "--json"]) == 0
    restore_payload = json.loads(capsys.readouterr().out)
    assert restore_payload["home"] == str(target.resolve()) and restore_payload["object_count"] == 1

    assert cli.main(["restore", str(archive), "--home", str(target)]) == 1
    assert "已有数据库" in capsys.readouterr().err


def _base_manifest() -> dict[str, object]:
    return {
        "format": BACKUP_FORMAT,
        "format_version": BACKUP_FORMAT_VERSION,
        "created_at": "2026-12-21T00:00:00Z",
        "schema_version": SCHEMA_VERSION,
        "asset_count": 0,
        "object_count": 0,
        "files": [{"path": DB_NAME, "size_bytes": 1, "sha256": "a" * 64}],
    }


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda data: data.update(files=[{"path": DB_NAME}]), "size_bytes"),
        (lambda data: data.update(files=["bad"]), "必须是对象"),
        (lambda data: data.update(files=[{"path": "bad\\path", "size_bytes": 1, "sha256": "a" * 64}]), "非法路径"),
        (lambda data: data.update(files=[{"path": "/abs", "size_bytes": -1, "sha256": "a" * 64}]), "非法路径"),
        (lambda data: data.update(files=[{"path": "bad//path", "size_bytes": 1, "sha256": "a" * 64}]), "非法路径"),
        (lambda data: data.update(files=[{"path": DB_NAME, "size_bytes": True, "sha256": "a" * 64}]), "size_bytes"),
        (lambda data: data.update(files=[{"path": DB_NAME, "size_bytes": 1, "sha256": "xyz"}]), "sha256"),
        (lambda data: data.update(format="other"), "格式"),
        (lambda data: data.update(created_at=" "), "created_at"),
        (lambda data: data.update(schema_version=0), "schema_version"),
        (lambda data: data.update(asset_count=-1), "数量非法"),
        (lambda data: data.update(files=[]), "files 清单"),
        (
            lambda data: data.update(
                files=[
                    {"path": DB_NAME, "size_bytes": 1, "sha256": "a" * 64},
                    {"path": DB_NAME, "size_bytes": 1, "sha256": "a" * 64},
                ]
            ),
            "重复文件",
        ),
        (lambda data: data.update(files=[{"path": "other.txt", "size_bytes": 1, "sha256": "a" * 64}]), "缺少"),
        (
            lambda data: data.update(
                files=[
                    {"path": DB_NAME, "size_bytes": 1, "sha256": "a" * 64},
                    {"path": "other/x", "size_bytes": 1, "sha256": "a" * 64},
                ]
            ),
            "未知路径",
        ),
        (
            lambda data: data.update(
                files=[
                    {"path": DB_NAME, "size_bytes": 1, "sha256": "a" * 64},
                    {"path": "objects/../evil.txt", "size_bytes": 1, "sha256": "a" * 64},
                ]
            ),
            "非法路径",
        ),
        (
            lambda data: data.update(
                files=[
                    {"path": DB_NAME, "size_bytes": 1, "sha256": "a" * 64},
                    {"path": "objects/not-a-key.png", "size_bytes": 1, "sha256": "a" * 64},
                ],
                object_count=1,
            ),
            "非法对象 key",
        ),
        (
            lambda data: data.update(
                files=[
                    {"path": DB_NAME, "size_bytes": 1, "sha256": "a" * 64},
                    {"path": "objects/images/2026/12/aaaaaaaaaaaa.png", "size_bytes": 1, "sha256": "a" * 64},
                ],
                object_count=0,
            ),
            "对象数量",
        ),
    ],
)
def test_manifest_validation_errors(mutate: object, expected: str) -> None:
    data = _base_manifest()
    assert callable(mutate)
    mutate(data)
    with pytest.raises(CubbyError) as excinfo:
        _parse_manifest(data)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    assert expected in excinfo.value.message


def test_parse_manifest_rejects_non_object() -> None:
    with pytest.raises(CubbyError) as excinfo:
        _parse_manifest(["bad"])
    assert "顶层" in excinfo.value.message


def test_load_manifest_zip_errors(tmp_path: Path) -> None:
    missing = tmp_path / "missing.zip"
    with zipfile.ZipFile(missing, "w") as zf:
        zf.writestr("library.db", b"x")
    with zipfile.ZipFile(missing) as zf, pytest.raises(CubbyError) as excinfo:
        load_manifest(zf)
    assert "缺少 manifest.json" in excinfo.value.message

    bad_json = tmp_path / "bad-json.zip"
    with zipfile.ZipFile(bad_json, "w") as zf:
        zf.writestr("manifest.json", "{bad")
    with zipfile.ZipFile(bad_json) as zf, pytest.raises(CubbyError) as excinfo2:
        load_manifest(zf)
    assert "不是合法 JSON" in excinfo2.value.message

    oversized = tmp_path / "oversized.zip"
    with zipfile.ZipFile(oversized, "w") as zf:
        zf.writestr("manifest.json", "x" * (5 * 1024 * 1024 + 1))
    with zipfile.ZipFile(oversized) as zf, pytest.raises(CubbyError) as excinfo3:
        load_manifest(zf)
    assert "过大" in excinfo3.value.message


def test_inspect_and_snapshot_database_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(CubbyError) as excinfo:
        inspect_database(tmp_path / "missing.db")
    assert excinfo.value.code == "NOT_FOUND"
    with pytest.raises(CubbyError) as excinfo2:
        snapshot_database(tmp_path / "missing.db", tmp_path / "target.db")
    assert excinfo2.value.code == "NOT_FOUND"

    empty_db = tmp_path / "empty.db"
    empty_db.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(empty_db)
    conn.close()
    with pytest.raises(CubbyError) as excinfo4:
        inspect_database(empty_db)
    assert excinfo4.value.code == "STORAGE_ERROR"

    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo5:
        snapshot_database(empty_db, blocker / "target.db")
    assert excinfo5.value.code == "STORAGE_ERROR"

    def broken_connect(_path: Path) -> object:
        raise CubbyError("STORAGE_ERROR", "boom")

    monkeypatch.setattr(storage_backup, "connect", broken_connect)
    with pytest.raises(CubbyError) as excinfo6:
        snapshot_database(empty_db, tmp_path / "target2.db")
    assert excinfo6.value.code == "STORAGE_ERROR"
