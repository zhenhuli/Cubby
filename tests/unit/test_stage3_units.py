from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from cubby_library.config import Config, load_config
from cubby_library.errors import CubbyError
from cubby_library.services import contracts as contracts_module
from cubby_library.services.asset_helpers import field_summary, update_audit_detail
from cubby_library.services.media import (
    image_dimensions,
    media_mime_for_key,
    probe_asset_object,
    validate_preview_object,
    validate_proxy_object,
)
from cubby_library.services.variants import resolve_variant
from cubby_library.services.vector_state import VectorStates, inspect_models
from cubby_library.storage.assets import AssetRow
from cubby_library.storage.objects import ObjectStore
from tests.helpers import image_bytes


def _default_config() -> Config:
    return load_config(Path("__missing_home__"), env={})


def _write_model(home: Path, name: str, files: dict[str, bytes]) -> None:
    folder = home / "models" / name
    folder.mkdir(parents=True, exist_ok=True)
    for filename, content in files.items():
        (folder / filename).write_bytes(content)


def test_models_availability_branches(tmp_path: Path, monkeypatch: Any) -> None:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    config = _default_config()
    monkeypatch.setattr("cubby_library.embedding.provider.missing_runtime_dependencies", lambda: [])
    assert inspect_models(home, config)["text"].reason.startswith("模型文件缺失")
    assert "model.onnx" in inspect_models(home, config)["text"].reason
    assert "model_quantized.onnx" in inspect_models(home, config)["image"].reason
    _write_model(home, config.vector.text_model, {"model.onnx": b"x", "tokenizer.json": b"{}"})
    text_info = inspect_models(home, config)["text"]
    assert text_info.available is True and text_info.reason == ""
    _write_model(
        home,
        config.vector.image_model,
        {"vision_model.onnx": b"x", "text_model.onnx": b"y", "tokenizer.json": b"{}"},
    )
    image_info = inspect_models(home, config)["image"]
    assert "preprocessor_config.json" in image_info.reason
    _write_model(home, config.vector.image_model, {"preprocessor_config.json": b"{}"})
    assert inspect_models(home, config)["image"].available is True
    single_home = tmp_path / "single"
    _write_model(
        single_home,
        config.vector.image_model,
        {
            "model_quantized.onnx": b"x",
            "tokenizer.json": b"{}",
            "preprocessor_config.json": b"{}",
        },
    )
    assert inspect_models(single_home, config)["image"].available is True
    monkeypatch.setattr("cubby_library.embedding.provider.missing_runtime_dependencies", lambda: ["onnxruntime"])
    deps_info = inspect_models(home, config)["text"]
    assert deps_info.available is False and "向量运行时依赖缺失" in deps_info.reason
    off_home = tmp_path / "off"
    (off_home / "config").mkdir(parents=True)
    (off_home / "config" / "cubby.json").write_text('{"vector": {"mode": "off"}}', encoding="utf-8")
    off_config = load_config(off_home, env={})
    assert "vector.mode=off" in inspect_models(off_home, off_config)["text"].reason


def test_vector_states_status_branches(tmp_path: Path, monkeypatch: Any) -> None:
    config = _default_config()
    states = VectorStates(tmp_path, config)
    assert states.status_for("image", has_text=True, has_image=True) == {
        "text": "unavailable",
        "image": "unavailable",
    }
    assert states.status_for("audio", has_text=True, has_image=True) == {
        "text": "unavailable",
        "image": "unavailable",
    }
    assert states.search_notes() == ["vector: unavailable", "visual: unavailable"]
    monkeypatch.setattr(VectorStates, "text_available", lambda self: True)
    assert states.status_for("image", has_text=True)["text"] == "ready"
    assert states.status_for("image", has_text=False)["text"] == "pending"
    monkeypatch.setattr(VectorStates, "image_available", lambda self: True)
    assert states.status_for("video", has_image=True)["image"] == "ready"
    assert states.status_for("video", has_image=False)["image"] == "pending"
    assert states.status_for("audio")["image"] == "unavailable"
    assert states.search_notes() == []


def test_media_helpers_and_dimensions(tmp_path: Path) -> None:
    store = ObjectStore(tmp_path / "objects")
    png = image_bytes("PNG", (20, 12))
    store.write_bytes("images/2026/12/aaaaaaaaaaaa.png", png)
    store.write_bytes("previews/2026/12/bbbbbbbbbbbb.jpg", image_bytes("JPEG", (16, 9)))
    store.write_bytes("previews/2026/12/cccccccccccc.mp4", b"x")
    store.write_bytes("proxies/2026/12/dddddddddddd.mp4", b"x")
    store.write_bytes("proxies/2026/12/eeeeeeeeeeee.jpg", b"x")
    assert probe_asset_object(store, "image", "images/2026/12/aaaaaaaaaaaa.png") == ("image/png", len(png))
    with pytest.raises(CubbyError) as mismatch:
        probe_asset_object(store, "video", "images/2026/12/aaaaaaaaaaaa.png")
    assert mismatch.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError) as unknown_ext:
        media_mime_for_key("images/2026/12/aaaaaaaaaaaa.xyz", "asset_key")
    assert unknown_ext.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError) as bad_key:
        media_mime_for_key("bad", "asset_key")
    assert bad_key.value.code == "INVALID_ARGUMENT"
    assert validate_preview_object(store, "previews/2026/12/bbbbbbbbbbbb.jpg") == "image/jpeg"
    with pytest.raises(CubbyError):
        validate_preview_object(store, "previews/2026/12/cccccccccccc.mp4")
    with pytest.raises(CubbyError):
        validate_preview_object(store, "previews/2026/12/ffffffffffff.jpg")
    assert validate_proxy_object(store, "proxies/2026/12/dddddddddddd.mp4", "video") == "video/mp4"
    with pytest.raises(CubbyError):
        validate_proxy_object(store, "proxies/2026/12/eeeeeeeeeeee.jpg", "video")
    with pytest.raises(CubbyError):
        validate_proxy_object(store, "proxies/2026/12/dddddddddddd.mp4", "image")
    with pytest.raises(CubbyError):
        validate_proxy_object(store, "proxies/2026/12/ffffffffffff.mp4", "video")
    assert image_dimensions(png, "image/png") == (20, 12)
    assert image_dimensions(image_bytes("JPEG", (8, 6)), "image/jpeg") == (8, 6)
    assert image_dimensions(image_bytes("WEBP", (9, 7)), "image/webp") == (9, 7)
    with pytest.raises(CubbyError) as bad_image:
        image_dimensions(b"nope", "image/png")
    assert bad_image.value.code == "UNSUPPORTED_MEDIA"
    with pytest.raises(CubbyError):
        image_dimensions(png, "image/jpeg")


def test_image_dimensions_rejects_decompression_bomb() -> None:
    import struct
    import zlib

    def chunk(kind: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 20000, 20000, 8, 2, 0, 0, 0)
    bomb = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b"")
    with pytest.raises(CubbyError) as error:
        image_dimensions(bomb, "image/png")
    assert error.value.code == "UNSUPPORTED_MEDIA"


def _row(**overrides: Any) -> AssetRow:
    values: dict[str, Any] = {
        "asset_id": "as_aaaaaaaaaaaa",
        "asset_key": "images/2026/12/aaaaaaaaaaaa.png",
        "file_hash": "a" * 64,
        "media_type": "image",
        "category": "",
        "caption": "caption",
        "description": "description",
        "extra_keywords": [],
        "attributes": {},
        "transcript": "",
        "technical": {},
        "preview_key": None,
        "proxy_key": None,
        "status": "active",
        "revision": 1,
        "owner": "本机",
        "batch_id": "",
        "created_at": "2026-12-17T00:00:00Z",
        "updated_at": "2026-12-17T00:00:00Z",
        "archived_at": None,
    }
    values.update(overrides)
    return AssetRow(**values)


def test_variants_and_asset_helpers() -> None:
    original = resolve_variant(_row(), "original")
    assert original.mime == "image/png" and original.suggested_filename == "aaaaaaaaaaaa.png"
    with pytest.raises(CubbyError) as preview_missing:
        resolve_variant(_row(), "preview")
    assert preview_missing.value.code == "NOT_FOUND"
    with pytest.raises(CubbyError) as proxy_missing:
        resolve_variant(_row(), "proxy")
    assert proxy_missing.value.code == "NOT_FOUND"
    with pytest.raises(CubbyError) as invalid_variant:
        resolve_variant(_row(), "other")
    assert invalid_variant.value.code == "INVALID_ARGUMENT"
    video = _row(
        media_type="video",
        asset_key="videos/2026/12/aaaaaaaaaaaa.mp4",
        preview_key="previews/2026/12/bbbbbbbbbbbb.jpg",
        proxy_key="proxies/2026/12/cccccccccccc.mp4",
        technical={"mime": "video/mp4", "source_filename": "原文件名.mp4"},
    )
    assert resolve_variant(video, "original").suggested_filename == "原文件名.mp4"
    assert resolve_variant(video, "preview").purpose == "preview"
    assert resolve_variant(video, "proxy").mime == "video/mp4"
    assert field_summary("短文本") == "短文本"
    assert "…（共 50 字）" in str(field_summary("长" * 50))
    assert field_summary([1, 2]) == {"count": 2}
    assert field_summary({"b": 1, "a": 2}) == {"keys": ["a", "b"]}
    assert field_summary(None) is None
    assert update_audit_detail({"caption": "旧"}) == {"changes": {"caption": {"old": "旧"}}}


def test_contracts_provider_edge_cases(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    provider = contracts_module.ContractProvider(home=home)
    assert provider.get_contract({"section": "vocabulary"})["version"] == 1
    with pytest.raises(CubbyError) as bad_section:
        provider.get_contract({"section": "bad"})
    assert bad_section.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError):
        provider.get_contract({"section": "guides", "names": "not-a-list"})
    with pytest.raises(CubbyError):
        provider.get_contract({"section": "schemas", "names": ["missing.json"]})
    with pytest.raises(CubbyError):
        contracts_module._guide_meta("x", "没有标题行")
    meta = contracts_module._guide_meta("x", "# 标题\n> 摘要：摘要内容\n正文")
    assert meta["title"] == "标题" and meta["summary"] == "摘要内容"
