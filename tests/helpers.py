"""阶段 3 测试辅助工具：运行根、图片字节、MCP/文件通道调用与资产上传流程。"""

from __future__ import annotations

import copy
import hashlib
import json
import random
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PIL import Image, ImageDraw
from starlette.testclient import TestClient

from cubby_library.embedding.provider import EncoderSet
from cubby_library.interfaces.context import AppContext, build_context
from cubby_library.interfaces.file_channel import create_file_app
from cubby_library.interfaces.rest.app import create_app


def image_bytes(
    fmt: str = "PNG", size: tuple[int, int] = (64, 48), color: tuple[int, int, int] = (210, 120, 60)
) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return buffer.getvalue()


def patterned_image(seed: int = 1, size: tuple[int, int] = (200, 150)) -> Image.Image:
    """生成高细节度合成场景，供感知哈希/近重复测试使用。"""
    rng = random.Random(seed)
    width, height = size
    sky = tuple(rng.randint(80, 240) for _ in range(3))
    ground = tuple(rng.randint(30, 200) for _ in range(3))
    image = Image.new("RGB", size, sky)
    draw = ImageDraw.Draw(image)
    horizon = rng.randint(height // 4, height * 3 // 4)
    draw.rectangle([0, horizon, width, height], fill=ground)
    for _ in range(rng.randint(5, 10)):
        x1 = rng.randint(-30, width)
        y1 = rng.randint(-30, height)
        x2 = x1 + rng.randint(15, 90)
        y2 = y1 + rng.randint(15, 80)
        color = tuple(rng.randint(0, 255) for _ in range(3))
        if rng.random() < 0.5:
            draw.ellipse([x1, y1, x2, y2], fill=color)
        else:
            draw.rectangle([x1, y1, x2, y2], fill=color)
    for y in range(0, height, 12):
        band = tuple((channel + rng.randint(-25, 25)) % 256 for channel in sky)
        draw.rectangle([0, y, width, y + 7], fill=band)
    return image


def image_to_bytes(image: Image.Image, fmt: str = "PNG", **save_kwargs: Any) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format=fmt, **save_kwargs)
    return buffer.getvalue()


def patterned_image_bytes(seed: int = 1, size: tuple[int, int] = (200, 150), **save_kwargs: Any) -> bytes:
    fmt = str(save_kwargs.pop("fmt", "PNG"))
    return image_to_bytes(patterned_image(seed, size), fmt, **save_kwargs)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def make_home(tmp_path: Path, config: dict[str, Any] | None = None) -> Path:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True, exist_ok=True)
    base: dict[str, Any] = {"server": {"open_browser": False}}
    if config:
        base = _merge(base, config)
    (home / "config" / "cubby.json").write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    return home


def host_headers(ctx: AppContext) -> dict[str, str]:
    """本机主人令牌的 Bearer 头（回环不再免凭证，主机测试用它模拟桌面自动登录）。"""
    return {"Authorization": f"Bearer {ctx.token_service.ensure_host_token().secret}"}


@contextmanager
def harness(
    home: Path,
    host: str = "127.0.0.1",
    context: AppContext | None = None,
    *,
    encoders: EncoderSet | None = None,
    start_worker: bool = True,
    start_maintenance: bool = True,
) -> Iterator[Any]:
    ctx = (
        context
        if context is not None
        else build_context(
            home,
            encoders=encoders,
            start_worker=start_worker,
            start_maintenance=start_maintenance,
        )
    )
    main_app = create_app(context=ctx)
    file_app = create_file_app(context=ctx)
    default_headers = host_headers(ctx) if host == "127.0.0.1" else None
    main_client = TestClient(main_app, base_url="http://127.0.0.1", client=(host, 50000), headers=default_headers)
    file_client = TestClient(file_app)
    try:
        yield ctx, main_client, file_client
    finally:
        main_client.close()
        file_client.close()
        ctx.close()


def mcp_result(
    client: TestClient,
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    headers: dict[str, str] | None = None,
    message_id: int = 1,
) -> dict[str, Any]:
    response = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": message_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        },
        headers=headers or {},
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    return result


def tool_payload(result: dict[str, Any]) -> dict[str, Any]:
    payload = result.get("structuredContent")
    if isinstance(payload, dict):
        return payload
    parsed = json.loads(result["content"][0]["text"])
    assert isinstance(parsed, dict)
    return parsed


def tool_ok(
    client: TestClient,
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    result = mcp_result(client, name, arguments, headers=headers)
    assert result.get("isError") is False, result
    return tool_payload(result)


def tool_err(
    client: TestClient,
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    result = mcp_result(client, name, arguments, headers=headers)
    assert result.get("isError") is True, result
    payload = tool_payload(result)
    error = payload["error"]
    assert isinstance(error, dict)
    return error


def upload_object(
    file_client: TestClient,
    main_client: TestClient,
    purpose: str,
    mime: str,
    data: bytes,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    arguments: dict[str, Any] = {"purpose": purpose, "mime": mime, "size_bytes": len(data)}
    issued = tool_ok(main_client, "get_upload_url", arguments, headers=headers)
    path = urlsplit(issued["upload_url"]).path
    response = file_client.put(path, content=data, headers={"Content-Type": mime})
    assert response.status_code == 200, response.text
    return issued


DEFAULT_DESCRIPTION = "这是一段足够长的素材描述，包含主体、场景、景别、光线与适用用途，用于满足二十字以上的校验要求。"


def image_create_payload(asset_key: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "asset_key": asset_key,
        "media_type": "image",
        "category": "",
        "caption": "测试图片标题",
        "description": DEFAULT_DESCRIPTION,
        "tags": ["测试", "图片"],
        "extra_keywords": ["样例"],
        "attributes": {"景别": "中景", "色调": "暖"},
        "transcript": "",
    }
    payload.update(overrides)
    return payload


def video_create_payload(asset_key: str, preview_key: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "asset_key": asset_key,
        "media_type": "video",
        "category": "clip",
        "caption": "测试视频标题",
        "description": DEFAULT_DESCRIPTION,
        "tags": ["测试", "视频"],
        "extra_keywords": ["样例"],
        "attributes": {"景别": "全景"},
        "transcript": "",
        "technical": {"duration": 8.5, "width": 1920, "height": 1080},
        "preview_key": preview_key,
    }
    payload.update(overrides)
    return payload


def audio_create_payload(asset_key: str, category: str = "bgm", **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "asset_key": asset_key,
        "media_type": "audio",
        "category": category,
        "caption": "测试音频标题",
        "description": DEFAULT_DESCRIPTION,
        "tags": ["测试", "音频"],
        "extra_keywords": ["样例"],
        "attributes": {"乐器": "木吉他"},
        "transcript": "",
        "technical": {"duration": 12.5},
    }
    if category == "voice":
        payload["transcript"] = "这是语音逐字稿内容。"
    payload.update(overrides)
    return payload


def _detect_image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if len(data) > 12 and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def create_image(
    main_client: TestClient,
    file_client: TestClient,
    data: bytes | None = None,
    *,
    headers: dict[str, str] | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    content = data if data is not None else image_bytes()
    mime = _detect_image_mime(content)
    issued = upload_object(file_client, main_client, "asset", mime, content, headers=headers)
    payload = image_create_payload(str(issued["object_key"]), file_hash=sha256_hex(content), **overrides)
    return tool_ok(main_client, "create_asset", payload, headers=headers)


def create_video(
    main_client: TestClient,
    file_client: TestClient,
    *,
    headers: dict[str, str] | None = None,
    preview_bytes: bytes | None = None,
    data: bytes | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    video_data = data if data is not None else b"\x00\x00\x00\x18ftypmp42" + b"\x01" * 32
    issued = upload_object(file_client, main_client, "asset", "video/mp4", video_data, headers=headers)
    preview = preview_bytes if preview_bytes is not None else image_bytes("JPEG")
    preview_issued = upload_object(file_client, main_client, "preview", "image/jpeg", preview, headers=headers)
    payload = video_create_payload(
        str(issued["object_key"]),
        str(preview_issued["object_key"]),
        file_hash=sha256_hex(video_data),
        **overrides,
    )
    return tool_ok(main_client, "create_asset", payload, headers=headers)


def create_audio(
    main_client: TestClient,
    file_client: TestClient,
    category: str = "bgm",
    *,
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    audio_data = data if data is not None else b"ID3" + bytes(range(64)) + category.encode("utf-8")
    issued = upload_object(file_client, main_client, "asset", "audio/mpeg", audio_data, headers=headers)
    payload = audio_create_payload(str(issued["object_key"]), category, file_hash=sha256_hex(audio_data), **overrides)
    return tool_ok(main_client, "create_asset", payload, headers=headers)


def create_token(host_client: TestClient, name: str, permission: str = "write") -> dict[str, Any]:
    response = host_client.post("/api/tokens", json={"name": name, "permission": permission})
    assert response.status_code == 201, response.text
    payload = response.json()
    assert isinstance(payload, dict)
    return payload


def auth_headers(token: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {token['secret']}"}


def write_config(home: Path, config: dict[str, Any]) -> None:
    path = home / "config" / "cubby.json"
    existing = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    merged = _merge(existing, config)
    path.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
