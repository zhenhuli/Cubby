from __future__ import annotations

import contextlib
import http.server
import socket
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.interfaces import cli_remote


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


class _TruncatedGet(_QuietHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", "100")
        self.end_headers()
        self.wfile.write(b"0123456789")
        self.wfile.flush()
        self.close_connection = True


class _CompleteGet(_QuietHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", "10")
        self.end_headers()
        self.wfile.write(b"0123456789")
        self.wfile.flush()


class _ChunkedTruncatedGet(_QuietHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        self.wfile.write(b"5\r\nhello\r\n")
        self.wfile.flush()
        self.close_connection = True


class _TruncatedPut(_QuietHandler):
    def do_PUT(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "50")
        self.end_headers()
        self.wfile.write(b'{"ok": true')
        self.wfile.flush()
        self.close_connection = True


@contextlib.contextmanager
def _http_server(handler: type[http.server.BaseHTTPRequestHandler]) -> Iterator[int]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield int(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@contextlib.contextmanager
def _raw_server(response: bytes) -> Iterator[int]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)

    def serve() -> None:
        conn, _ = sock.accept()
        try:
            conn.recv(65536)
            conn.sendall(response)
        finally:
            conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield int(sock.getsockname()[1])
    finally:
        sock.close()
        thread.join(timeout=5)


def test_download_truncated_response_cleans_part_and_fails(tmp_path: Path) -> None:
    target = tmp_path / "out.bin"
    with _http_server(_TruncatedGet) as port, pytest.raises(CubbyError) as excinfo:
        cli_remote._download_to(f"http://127.0.0.1:{port}/download/tok", target, False)
    assert excinfo.value.code == "RUNTIME_UNAVAILABLE"
    assert not target.exists()
    assert not (tmp_path / "out.bin.part").exists()


def test_download_interrupted_chunked_response_maps_error(tmp_path: Path) -> None:
    target = tmp_path / "out.bin"
    with _http_server(_ChunkedTruncatedGet) as port, pytest.raises(CubbyError) as excinfo:
        cli_remote._download_to(f"http://127.0.0.1:{port}/download/tok", target, False)
    assert excinfo.value.code == "RUNTIME_UNAVAILABLE"
    assert not target.exists()
    assert not (tmp_path / "out.bin.part").exists()


def test_download_expected_size_mismatch_fails(tmp_path: Path) -> None:
    target = tmp_path / "out.bin"
    with _http_server(_CompleteGet) as port, pytest.raises(CubbyError) as excinfo:
        cli_remote._download_to(f"http://127.0.0.1:{port}/download/tok", target, False, expected_size=11)
    assert excinfo.value.code == "INTERNAL_ERROR"
    assert not target.exists()
    assert not (tmp_path / "out.bin.part").exists()
    with _http_server(_CompleteGet) as port:
        written = cli_remote._download_to(f"http://127.0.0.1:{port}/download/tok", target, False, expected_size=10)
    assert written == 10
    assert target.read_bytes() == b"0123456789"


def test_put_file_truncated_response_maps_error(tmp_path: Path) -> None:
    source = tmp_path / "in.bin"
    source.write_bytes(b"abc")
    with _http_server(_TruncatedPut) as port, pytest.raises(CubbyError) as excinfo:
        cli_remote._put_file(f"http://127.0.0.1:{port}/upload/tok", source, "application/octet-stream")
    assert excinfo.value.code == "RUNTIME_UNAVAILABLE"
    assert "响应异常或连接中断" in excinfo.value.message


def test_mcp_post_truncated_chunked_response_maps_error() -> None:
    response = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n"
    with _raw_server(response) as port:
        client = cli_remote.McpClient(f"http://127.0.0.1:{port}", timeout=5)
        with pytest.raises(CubbyError) as excinfo:
            client._post({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert excinfo.value.code == "RUNTIME_UNAVAILABLE"


def test_run_download_passes_expected_size(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / "copy.bin"
    seen: dict[str, Any] = {}

    class _FakeClient:
        def __init__(self, server: str, token: str | None) -> None:
            self.server = server
            self.token = token

        def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            assert name == "get_download_url"
            assert arguments == {"asset_id": "as_0123456789ab", "variant": "original"}
            return {
                "download_url": "http://127.0.0.1:9/download/tok",
                "size_bytes": 7,
                "suggested_filename": "a.bin",
            }

    def fake_download(url: str, path: Path, force: bool, *, expected_size: int | None = None) -> int:
        seen.update({"url": url, "path": path, "force": force, "expected_size": expected_size})
        path.write_bytes(b"1234567")
        return 7

    monkeypatch.setattr(cli_remote, "_resolve_server", lambda _args: ("http://127.0.0.1:9", None))
    monkeypatch.setattr(cli_remote, "McpClient", _FakeClient)
    monkeypatch.setattr(cli_remote, "_download_to", fake_download)
    args = SimpleNamespace(asset_id="as_0123456789ab", variant="original", output=str(target), force=False, json=False)
    assert cli_remote.run_download(args) == 0
    assert seen == {
        "url": "http://127.0.0.1:9/download/tok",
        "path": target,
        "force": False,
        "expected_size": 7,
    }
    assert target.read_bytes() == b"1234567"


def test_put_file_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(CubbyError) as excinfo:
        cli_remote._put_file("http://127.0.0.1:9/upload/tok", tmp_path / "missing.bin", "application/octet-stream")
    assert excinfo.value.code == "INVALID_ARGUMENT"


def test_explicit_server_without_scheme_is_normalized(tmp_path: Path) -> None:
    args = SimpleNamespace(server="192.168.1.50:8765", token="cb_explicit", home=str(tmp_path))
    assert cli_remote._resolve_server(args) == ("http://192.168.1.50:8765", "cb_explicit")
    assert cli_remote.McpClient("localhost:9999").url == "http://localhost:9999/mcp"
    assert cli_remote.McpClient("https://cubby.example.com/").url == "https://cubby.example.com/mcp"


@pytest.mark.parametrize("bad", ["", "   ", "ftp://cubby.example", "http://[bad", "http://host:99999", "http://"])
def test_invalid_server_url_raises_cubby_error(bad: str) -> None:
    args = SimpleNamespace(server=bad, token=None, home=None)
    if bad.strip():
        with pytest.raises(CubbyError) as excinfo:
            cli_remote._resolve_server(args)
        assert excinfo.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError) as excinfo:
        cli_remote.McpClient(bad)
    assert excinfo.value.code == "INVALID_ARGUMENT"
