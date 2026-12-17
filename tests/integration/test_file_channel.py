from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from cubby_library import __version__
from cubby_library.auth.encoding import encode_signed_payload
from cubby_library.auth.file_tokens import (
    JtiRegistry,
    compute_upload_max_bytes,
    issue_file_token,
)
from cubby_library.auth.keys import file_signing_key
from cubby_library.config import load_config
from cubby_library.errors import CubbyError
from cubby_library.interfaces.context import AppContext, build_context
from cubby_library.interfaces.file_channel import create_file_app, create_file_state, iter_upload_chunks
from cubby_library.storage.objects import ObjectStore

IMAGE_KEY = "images/2026/01/abcdef012345.png"
PREVIEW_KEY = "previews/2026/01/abcdef012345.jpg"
PROXY_KEY = "proxies/2026/01/abcdef012345.mp4"


class _Clock:
    def __init__(self, value: float = 1000.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


class _SteppingClock:
    def __init__(self, start: float = 1000.0, step: float = 12.0) -> None:
        self.value = start
        self.step = step

    def __call__(self) -> float:
        current = self.value
        self.value += self.step
        return current


def _context(tmp_path: Path) -> AppContext:
    home = tmp_path / "home"
    return build_context(home, load_config(home, env={}))


def _client(app: Any) -> TestClient:
    return TestClient(app, client=("127.0.0.1", 50000))


def _sign_payload(key: bytes, payload: object, *, sort_keys: bool = True) -> str:
    return encode_signed_payload(
        key, json.dumps(payload, ensure_ascii=False, sort_keys=sort_keys, separators=(",", ":"))
    )


def _token(
    context: AppContext,
    clock: _Clock,
    *,
    op: str = "upload",
    object_key: str = IMAGE_KEY,
    mime: str = "image/png",
    purpose: str = "asset",
    max_bytes: int = 4096,
    ttl_seconds: int = 900,
    jti: str | None = None,
) -> str:
    return issue_file_token(
        file_signing_key(context.session_key),
        purpose=purpose,
        object_key=object_key,
        mime=mime,
        max_bytes=max_bytes,
        op=op,
        ttl_seconds=ttl_seconds,
        now=clock.value,
        jti=jti,
    )


def _error_code(response: Any) -> str:
    return str(response.json()["error"]["code"])


def test_file_channel_health_and_errors(tmp_path: Path) -> None:
    context = _context(tmp_path)
    app = create_file_app(context=context)
    client = _client(app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "service": "cubby", "version": __version__}
    missing_route = client.get("/unknown")
    assert missing_route.status_code == 404
    assert _error_code(missing_route) == "NOT_FOUND"
    wrong_method = client.post("/health")
    assert wrong_method.status_code == 405
    assert _error_code(wrong_method) == "INVALID_ARGUMENT"


def test_upload_and_download_roundtrip(tmp_path: Path) -> None:
    context = _context(tmp_path)
    clock = _Clock(1000.0)
    app = create_file_app(context=context, clock=clock)
    client = _client(app)
    data = b"fake-png-binary-\x00\x01\x02"
    upload_token = _token(context, clock, max_bytes=compute_upload_max_bytes(len(data)), jti="j-upload")
    response = client.put(f"/upload/{upload_token}", content=data)
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "object_key": IMAGE_KEY, "size_bytes": len(data), "mime": "image/png"}
    object_path = context.objects_root / IMAGE_KEY
    assert object_path.read_bytes() == data
    assert list(context.objects_root.rglob("*.part")) == []

    # 上传令牌单次使用：重复提交 401 且不覆盖已有对象
    replay = client.put(f"/upload/{upload_token}", content=b"other")
    assert replay.status_code == 401
    assert _error_code(replay) == "UNAUTHORIZED"
    assert object_path.read_bytes() == data

    # 上传令牌不能用于下载
    assert client.get(f"/download/{upload_token}").status_code == 401

    download_token = _token(context, clock, op="download", jti="j-download")
    for _ in range(2):
        download = client.get(f"/download/{download_token}")
        assert download.status_code == 200
        assert download.content == data
        assert download.headers["content-type"].startswith("image/png")
        assert download.headers["content-length"] == str(len(data))
    # 下载令牌不能用于上传
    assert client.put(f"/upload/{download_token}", content=b"x").status_code == 401
    clock.value += 900
    assert client.get(f"/download/{download_token}").status_code == 401


def test_preview_and_proxy_uploads(tmp_path: Path) -> None:
    context = _context(tmp_path)
    clock = _Clock(1000.0)
    client = _client(create_file_app(context=context, clock=clock))
    preview_token = _token(
        context,
        clock,
        purpose="preview",
        object_key=PREVIEW_KEY,
        mime="image/jpeg",
        jti="j-preview",
    )
    preview = client.put(f"/upload/{preview_token}", content=b"jpg")
    assert preview.status_code == 200
    assert preview.json()["mime"] == "image/jpeg"
    proxy_token = _token(
        context,
        clock,
        purpose="proxy",
        object_key=PROXY_KEY,
        mime="video/mp4",
        max_bytes=2048,
        jti="j-proxy",
    )
    proxy = client.put(f"/upload/{proxy_token}", content=b"mp4")
    assert proxy.status_code == 200
    assert proxy.json()["object_key"] == PROXY_KEY
    assert (context.objects_root / PREVIEW_KEY).read_bytes() == b"jpg"
    assert (context.objects_root / PROXY_KEY).read_bytes() == b"mp4"


def test_upload_too_large_cleans_part_and_consumes_token(tmp_path: Path) -> None:
    context = _context(tmp_path)
    clock = _Clock(1000.0)
    client = _client(create_file_app(context=context, clock=clock))
    limit = compute_upload_max_bytes(0)
    token = _token(context, clock, max_bytes=limit, jti="j-too-large")
    response = client.put(f"/upload/{token}", content=b"x" * (limit + 1))
    assert response.status_code == 413
    error = response.json()["error"]
    assert error["code"] == "PAYLOAD_TOO_LARGE"
    assert error["details"] == {"max_bytes": limit, "size_bytes": limit + 1}
    assert not (context.objects_root / IMAGE_KEY).exists()
    assert list(context.objects_root.rglob("*.part")) == []
    # 失败后同一上传令牌不可复用，需要重新申请
    replay = client.put(f"/upload/{token}", content=b"ok")
    assert replay.status_code == 401


def test_upload_conflict_existing_object(tmp_path: Path) -> None:
    context = _context(tmp_path)
    clock = _Clock(1000.0)
    client = _client(create_file_app(context=context, clock=clock))
    store = ObjectStore(context.objects_root)
    store.write_bytes(IMAGE_KEY, b"old")
    token = _token(context, clock, jti="j-conflict")
    response = client.put(f"/upload/{token}", content=b"new")
    assert response.status_code == 409
    assert _error_code(response) == "CONFLICT"
    assert store.read_bytes(IMAGE_KEY) == b"old"
    assert list(context.objects_root.rglob("*.part")) == []


def test_upload_expired_at_start_and_mid_stream(tmp_path: Path) -> None:
    context = _context(tmp_path)
    clock = _Clock(1000.0)
    client = _client(create_file_app(context=context, clock=clock))
    token = _token(context, clock, ttl_seconds=10, jti="j-expired")
    clock.value = 1010.0
    expired = client.put(f"/upload/{token}", content=b"data")
    assert expired.status_code == 401
    assert _error_code(expired) == "UNAUTHORIZED"
    assert list(context.objects_root.rglob("*.part")) == []
    assert not (context.objects_root / IMAGE_KEY).exists()

    # 流式写入过程中过期：读完第一块后即中止并清理 .part
    stepping = _SteppingClock(start=2000.0, step=12.0)
    app2 = create_file_app(context=context, clock=stepping)
    client2 = _client(app2)
    token2 = issue_file_token(
        file_signing_key(context.session_key),
        purpose="asset",
        object_key=IMAGE_KEY,
        mime="image/png",
        max_bytes=4096,
        op="upload",
        ttl_seconds=30,
        now=2000.0,
        jti="j-midstream",
    )
    midstream = client2.put(f"/upload/{token2}", content=b"x" * 100)
    assert midstream.status_code == 401
    assert _error_code(midstream) == "UNAUTHORIZED"
    assert not (context.objects_root / IMAGE_KEY).exists()
    assert list(context.objects_root.rglob("*.part")) == []


def test_iter_upload_chunks_timeout_aborts(tmp_path: Path) -> None:
    async def slow_stream() -> Any:
        yield b"first"
        await asyncio.sleep(0.2)
        yield b"second"

    async def collect() -> list[bytes]:
        chunks: list[bytes] = []
        exp = time.time() + 0.05
        async for chunk in iter_upload_chunks(slow_stream(), exp, time.time):
            chunks.append(chunk)
        return chunks

    with pytest.raises(CubbyError) as excinfo:
        asyncio.run(collect())
    assert excinfo.value.code == "UNAUTHORIZED"


def test_iter_upload_chunks_success_and_expired_before_read() -> None:
    async def stream() -> Any:
        yield b"a"
        yield b"b"

    async def collect(stream_obj: Any, exp: float, clock: Any) -> list[bytes]:
        return [chunk async for chunk in iter_upload_chunks(stream_obj, exp, clock)]

    assert asyncio.run(collect(stream(), 100.0, lambda: 0.0)) == [b"a", b"b"]
    with pytest.raises(CubbyError) as excinfo:
        asyncio.run(collect(stream(), 100.0, lambda: 100.0))
    assert excinfo.value.code == "UNAUTHORIZED"


def test_download_missing_object_and_invalid_tokens(tmp_path: Path) -> None:
    context = _context(tmp_path)
    clock = _Clock(1000.0)
    client = _client(create_file_app(context=context, clock=clock))
    missing_token = _token(context, clock, op="download", jti="j-missing")
    missing = client.get(f"/download/{missing_token}")
    assert missing.status_code == 404
    assert _error_code(missing) == "NOT_FOUND"

    upload_token = _token(context, clock, jti="j-tamper")
    tampered = upload_token[:-1] + ("A" if upload_token[-1] != "A" else "B")
    assert client.put(f"/upload/{tampered}", content=b"x").status_code == 401
    assert client.put("/upload/no-dot-token", content=b"x").status_code == 401
    other_key = file_signing_key(b"o" * 64)
    wrong_key_token = issue_file_token(
        other_key,
        purpose="asset",
        object_key=IMAGE_KEY,
        mime="image/png",
        max_bytes=2048,
        op="upload",
        now=1000.0,
    )
    assert client.put(f"/upload/{wrong_key_token}", content=b"x").status_code == 401


def test_signed_tokens_reject_path_traversal_and_bad_media(tmp_path: Path) -> None:
    context = _context(tmp_path)
    clock = _Clock(1000.0)
    client = _client(create_file_app(context=context, clock=clock))
    key = file_signing_key(context.session_key)
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"secret-outside")
    base: dict[str, object] = {
        "purpose": "asset",
        "object_key": "../outside.png",
        "mime": "image/png",
        "max_bytes": 2048,
        "exp": 2000,
        "jti": "j-traversal",
        "op": "upload",
    }
    traversal_download = _sign_payload(key, {**base, "op": "download"})
    response = client.get(f"/download/{traversal_download}")
    assert response.status_code == 400
    assert _error_code(response) == "INVALID_ARGUMENT"
    assert b"secret-outside" not in response.content
    traversal_upload = _sign_payload(key, base)
    uploaded = client.put(f"/upload/{traversal_upload}", content=b"malicious")
    assert uploaded.status_code == 400
    assert _error_code(uploaded) == "INVALID_ARGUMENT"
    assert outside.read_bytes() == b"secret-outside"

    bad_mime = _sign_payload(key, {**base, "object_key": IMAGE_KEY, "mime": "text/plain"})
    assert client.put(f"/upload/{bad_mime}", content=b"x").status_code == 415
    bad_ext = _sign_payload(key, {**base, "object_key": IMAGE_KEY, "mime": "image/jpeg"})
    assert client.put(f"/upload/{bad_ext}", content=b"x").status_code == 415
    wrong_purpose = _sign_payload(key, {**base, "object_key": PREVIEW_KEY, "mime": "image/png"})
    assert client.put(f"/upload/{wrong_purpose}", content=b"x").status_code == 400
    assert list(context.objects_root.rglob("*.part")) == []
    assert not (context.objects_root / IMAGE_KEY).exists()


def test_create_file_state_direct(tmp_path: Path) -> None:
    context = _context(tmp_path)
    registry = JtiRegistry()
    clock = _Clock()
    state = create_file_state(context, clock=clock, jti_registry=registry)
    assert state.objects.root == context.objects_root
    assert state.jti_registry is registry
    assert state.clock is clock
    state_default = create_file_state(context)
    assert state_default.clock is not None
    assert isinstance(state_default.jti_registry, JtiRegistry)
