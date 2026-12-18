from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _popen_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return kwargs


def test_minimal_health_journey(tmp_path: Path) -> None:
    port = _free_port()
    file_port = _free_port()
    home = tmp_path / "home"
    env = os.environ.copy()
    env.pop("CUBBY_HOME", None)
    env.pop("CUBBY_ENV", None)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "cubby_library",
            "serve",
            "--home",
            str(home),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--file-port",
            str(file_port),
            "--no-browser",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **_popen_kwargs(),
    )
    response: httpx.Response | None = None
    file_response: httpx.Response | None = None
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                pytest.fail(f"服务提前退出，退出码 {proc.returncode}")
            try:
                response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=0.5)
                if response.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.2)
        assert response is not None and response.status_code == 200
        assert response.json()["status"] == "ok"
        assert response.json()["service"] == "cubby"
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                file_response = httpx.get(f"http://127.0.0.1:{file_port}/health", timeout=0.5)
                if file_response.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        assert file_response is not None and file_response.status_code == 200
        assert file_response.json()["service"] == "cubby"
        for name in ("data", "config", "logs", "models"):
            assert (home / name).is_dir()
        assert (home / "config" / "session-secret.txt").is_file()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
