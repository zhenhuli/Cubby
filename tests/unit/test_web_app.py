from __future__ import annotations

from starlette.testclient import TestClient

from cubby_library import APP_NAME, __version__
from cubby_library.interfaces.rest.app import create_app, health_payload


def test_health_payload() -> None:
    assert health_payload() == {"status": "ok", "service": APP_NAME, "version": __version__}


def test_health_endpoint() -> None:
    client = TestClient(create_app())
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "cubby", "version": __version__}


def test_index_page() -> None:
    client = TestClient(create_app())
    response = client.get("/")
    assert response.status_code == 200
    assert "Cubby" in response.text
    assert "https://" not in response.text
