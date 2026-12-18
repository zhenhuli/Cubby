from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from cubby_library.config import load_config
from cubby_library.services.transfers import TransferService


def _service(tmp_path: Path, public_host: str | None) -> TransferService:
    base = load_config(tmp_path, env={})
    config = replace(base, server=replace(base.server, public_host=public_host))
    return TransferService(
        config=config,
        db_path=tmp_path / "data" / "library.db",
        objects_root=tmp_path / "data" / "objects",
        session_key=b"k" * 32,
    )


@pytest.mark.parametrize(
    ("vector", "expected"),
    [
        ("192.168.1.5", "http://192.168.1.5:8766"),
        ("cubby.example:9000", "http://cubby.example:9000"),
        ("[::1]", "http://[::1]:8766"),
        ("[::1]:9000", "http://[::1]:9000"),
        ("::1", "http://[::1]:8766"),
        ("https://cubby.example.com", "https://cubby.example.com:8766"),
        ("https://cubby.example.com:443/", "https://cubby.example.com:443"),
    ],
)
def test_file_base_public_host_variants(tmp_path: Path, vector: str, expected: str) -> None:
    assert _service(tmp_path, vector)._file_base("127.0.0.1:8765") == expected


def test_file_base_uses_request_host_when_no_public_host(tmp_path: Path) -> None:
    service = _service(tmp_path, None)
    assert service._file_base("192.168.1.9:8765") == "http://192.168.1.9:8766"
    assert service._file_base("[fe80::1]:8765") == "http://[fe80::1]:8766"
    assert service._file_base(None) == "http://127.0.0.1:8766"
