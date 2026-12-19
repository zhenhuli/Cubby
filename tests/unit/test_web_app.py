from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from cubby_library import APP_NAME, __version__
from cubby_library.interfaces.rest.app import create_app, health_payload


def test_health_payload() -> None:
    assert health_payload() == {"status": "ok", "service": APP_NAME, "version": __version__}


def test_health_endpoint(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / "home"), base_url="http://127.0.0.1")
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "cubby", "version": __version__}


def test_index_page(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / "home"), base_url="http://127.0.0.1")
    response = client.get("/")
    assert response.status_code == 200
    assert "Cubby" in response.text
    assert "https://" not in response.text
