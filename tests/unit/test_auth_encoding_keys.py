from __future__ import annotations

from pathlib import Path

import pytest

from cubby_library.auth.encoding import (
    b64url_decode,
    b64url_encode,
    decode_signed_payload,
    encode_signed_payload,
    hmac_signature,
)
from cubby_library.auth.keys import (
    cookie_signing_key,
    derive_key,
    file_signing_key,
    load_or_create_secret,
    session_secret_path,
)
from cubby_library.errors import CubbyError


def test_b64url_roundtrip_and_strict_errors() -> None:
    raw = b"\x00\xffhello-cubby"
    encoded = b64url_encode(raw)
    assert "=" not in encoded
    assert b64url_decode(encoded) == raw
    for bad in ("", "a+b", "abc/", "A", "AB", "===="):
        with pytest.raises(ValueError):
            b64url_decode(bad)


def test_signed_payload_roundtrip_and_tamper() -> None:
    key = b"k" * 32
    token = encode_signed_payload(key, '{"a":1}')
    assert token.count(".") == 1
    assert decode_signed_payload(key, token) == '{"a":1}'
    with pytest.raises(ValueError):
        decode_signed_payload(b"other" * 8, token)

    segment, signature = token.split(".", 1)
    for bad in (
        token.replace(segment, "eyJhIjoyfQ", 1),
        f"{segment}.{signature[:-1]}",
        segment,
        f"{token}.extra",
        f".{signature}",
        f"{segment}.",
        f"a+b.{signature}",
    ):
        with pytest.raises(ValueError):
            decode_signed_payload(key, bad)


def test_decode_signed_payload_rejects_bad_segment_even_with_valid_signature() -> None:
    key = b"k" * 32
    segment = "a+b"
    signature = b64url_encode(hmac_signature(key, segment))
    with pytest.raises(ValueError):
        decode_signed_payload(key, f"{segment}.{signature}")


def test_load_or_create_secret_generates_and_reuses(tmp_path: Path) -> None:
    home = tmp_path / "home"
    path = session_secret_path(home)
    assert path == home / "config" / "session-secret.txt"
    first = load_or_create_secret(home)
    assert len(first) == 64
    assert path.is_file()
    assert load_or_create_secret(home) == first


def test_load_or_create_secret_leaves_no_temp_file(tmp_path: Path) -> None:
    home = tmp_path / "home"
    secret = load_or_create_secret(home)
    assert len(secret) == 64
    assert sorted(path.name for path in (home / "config").iterdir()) == ["session-secret.txt"]


def test_secret_file_validation_errors(tmp_path: Path) -> None:
    home = tmp_path / "home"
    path = session_secret_path(home)
    path.parent.mkdir(parents=True)
    path.write_text(" \n", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        load_or_create_secret(home)
    assert excinfo.value.code == "CONFIG_ERROR"

    path.write_text("short", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        load_or_create_secret(home)
    assert excinfo.value.code == "CONFIG_ERROR"

    path.unlink()
    path.mkdir()
    with pytest.raises(CubbyError) as excinfo:
        load_or_create_secret(home)
    assert excinfo.value.code == "STORAGE_ERROR"


def test_secret_creation_race_reads_existing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    path = session_secret_path(home)
    existing = "a" * 64
    path.parent.mkdir(parents=True)
    path.write_text(existing, encoding="utf-8")
    original_exists = Path.exists

    def fake_exists(self: Path) -> bool:
        if self == path:
            return False
        return original_exists(self)

    monkeypatch.setattr(Path, "exists", fake_exists)
    assert load_or_create_secret(home) == existing.encode("utf-8")


def test_secret_write_failure_maps_storage_error(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config").write_text("not a dir", encoding="utf-8")
    with pytest.raises(CubbyError) as excinfo:
        load_or_create_secret(home)
    assert excinfo.value.code == "STORAGE_ERROR"


def test_derived_keys_are_domain_separated() -> None:
    master = b"m" * 64
    cookie_key = cookie_signing_key(master)
    file_key = file_signing_key(master)
    assert cookie_key != file_key
    assert len(cookie_key) == 32
    assert cookie_key == derive_key(master, b"cubby:cookie-session")
    assert file_key == derive_key(master, b"cubby:file-channel")
