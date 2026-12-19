"""阶段 4 单元测试：模型清单校验、本地/在线拉取与原子替换（docs/05 §4）。"""

from __future__ import annotations

import importlib
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from cubby_library.config import Config, load_config
from cubby_library.embedding import manifest, model_files
from cubby_library.embedding.model_cards import builtin_card
from cubby_library.errors import CubbyError

MINIMAL_ONNX = b"\x08\x07\x12\x04test\x3a\x02\x0a\x00"
TEXT_CARD = builtin_card("bge-small-zh-v1.5")
IMAGE_CARD = builtin_card("chinese-clip-vit-b16")
assert TEXT_CARD is not None and IMAGE_CARD is not None


def _config(tmp_path: Path) -> Config:
    root = tmp_path / "home"
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "cubby.json").write_text(json.dumps({}), encoding="utf-8")
    return load_config(root, env={})


def _write_model(folder: Path, kind: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if kind == "text":
        (folder / "model.onnx").write_bytes(MINIMAL_ONNX)
        (folder / "tokenizer.json").write_text("{}", encoding="utf-8")
        return
    (folder / "model_quantized.onnx").write_bytes(MINIMAL_ONNX)
    (folder / "tokenizer.json").write_text("{}", encoding="utf-8")
    (folder / "preprocessor_config.json").write_text("{}", encoding="utf-8")


def test_structural_onnx_check_variants(tmp_path: Path, monkeypatch: Any) -> None:
    good = tmp_path / "good.onnx"
    good.write_bytes(MINIMAL_ONNX)
    manifest._structural_onnx_check(good)
    cases = [
        b"",
        b"\x08",  # 截断 varint
        b"\x00\x01",  # field 0
        b"\x0b\x00",  # wire 3
        b"\x08\x07",  # 无 graph
        b"\x10\x01\x3a\x02\x0a\x00",  # ir_version 缺失
        b"\x08\x00\x3a\x02\x0a\x00",  # ir_version 0
        b"\x08\x07\x3a\x05\x0a\x00",  # graph 长度越界
        b"\x08\x07\x12\x04test\x3a\x02\x0a\x00\x01\x00",  # field 0 尾随
    ]
    for index, payload in enumerate(cases):
        bad = tmp_path / f"bad{index}.onnx"
        bad.write_bytes(payload)
        with pytest.raises(CubbyError) as error:
            manifest._structural_onnx_check(bad)
        assert error.value.code == "MODEL_UNAVAILABLE"
    with pytest.raises(CubbyError):
        manifest._structural_onnx_check(tmp_path / "missing.onnx")


def test_load_onnx_session_without_and_with_runtime(tmp_path: Path, monkeypatch: Any) -> None:
    model = tmp_path / "model.onnx"
    model.write_bytes(MINIMAL_ONNX)
    monkeypatch.setattr(importlib, "import_module", lambda name: (_ for _ in ()).throw(ImportError(name)))
    assert manifest._load_onnx_session(model) is None

    class _GoodRuntime:
        class InferenceSession:
            def __init__(self, path: str, providers: list[str]) -> None:
                assert providers == ["CPUExecutionProvider"]
                self.path = path

    monkeypatch.setattr(importlib, "import_module", lambda name: _GoodRuntime())
    session = manifest._load_onnx_session(model)
    assert session is not None

    class _BadRuntime:
        class InferenceSession:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                raise RuntimeError("corrupt")

    monkeypatch.setattr(importlib, "import_module", lambda name: _BadRuntime())
    with pytest.raises(CubbyError) as bad:
        manifest._load_onnx_session(model)
    assert "ONNX 模型无法加载" in bad.value.message


def test_validate_model_folder_checks_all_artifacts(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    text_dir = tmp_path / "text"
    _write_model(text_dir, "text")
    manifest.validate_model_folder(TEXT_CARD, text_dir)
    (text_dir / "tokenizer.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(CubbyError):
        manifest.validate_model_folder(TEXT_CARD, text_dir)
    (text_dir / "tokenizer.json").write_text("[]", encoding="utf-8")
    with pytest.raises(CubbyError):
        manifest.validate_model_folder(TEXT_CARD, text_dir)
    (text_dir / "tokenizer.json").unlink()
    with pytest.raises(CubbyError) as missing:
        manifest.validate_model_folder(TEXT_CARD, text_dir)
    assert "缺少" in missing.value.message

    image_dir = tmp_path / "image"
    _write_model(image_dir, "image")
    manifest.validate_model_folder(IMAGE_CARD, image_dir)
    (image_dir / "preprocessor_config.json").write_text("[]", encoding="utf-8")
    with pytest.raises(CubbyError):
        manifest.validate_model_folder(IMAGE_CARD, image_dir)
    (image_dir / "preprocessor_config.json").write_text("{}", encoding="utf-8")
    (image_dir / "model_quantized.onnx").unlink()
    (image_dir / "vision_model.onnx").write_bytes(MINIMAL_ONNX)
    (image_dir / "text_model.onnx").write_bytes(MINIMAL_ONNX)
    manifest.validate_model_folder(IMAGE_CARD, image_dir)
    checked = tmp_path / "image2"
    _write_model(checked, "image")
    (checked / "model_quantized.onnx").write_bytes(MINIMAL_ONNX)
    seen: list[str] = []
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: seen.append(path.name))
    manifest.validate_model_folder(IMAGE_CARD, checked)
    assert seen == ["model_quantized.onnx"]


def test_pull_local_and_skip_and_replace(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    config = _config(tmp_path)
    text_name, image_name = config.vector.text_model, config.vector.image_model
    home = tmp_path / "home"
    source_parent = tmp_path / "source"
    _write_model(source_parent / text_name, "text")
    _write_model(source_parent / image_name, "image")
    result = manifest.pull_models(home, config, target="all", from_dir=source_parent)
    models = result["models"]
    assert isinstance(models, dict) and set(models) == {text_name, image_name}
    assert models[text_name]["action"] == "pulled" and models[image_name]["action"] == "pulled"
    assert models[text_name]["source"].startswith("local:")
    assert models[text_name]["modality"] == "text" and models[image_name]["modality"] == "image"
    assert (home / "models" / text_name / "model.onnx").is_file()
    assert (home / "models" / image_name / "model_quantized.onnx").is_file()
    skipped = manifest.pull_models(home, config, target="text")
    assert skipped["models"][text_name]["action"] == "skipped"
    assert skipped["models"][text_name]["source"] == "existing"

    direct = tmp_path / "direct_text"
    _write_model(direct, "text")
    (direct / "tokenizer.json").write_text('{"changed": true}', encoding="utf-8")
    pulled = manifest.pull_models(home, config, target="text", from_dir=direct)
    assert pulled["models"][text_name]["action"] == "pulled"
    assert (home / "models" / text_name / "tokenizer.json").read_text(encoding="utf-8") == '{"changed": true}'

    broken_dest = home / "models" / image_name
    (broken_dest / "tokenizer.json").unlink()
    repaired = manifest.pull_models(home, config, target="image", from_dir=source_parent / image_name)
    assert repaired["models"][image_name]["action"] == "pulled"
    assert (broken_dest / "tokenizer.json").is_file()


def test_pull_local_error_paths_leave_existing_intact(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    config = _config(tmp_path)
    text_name = config.vector.text_model
    home = tmp_path / "home"
    with pytest.raises(CubbyError) as bad_target:
        manifest.pull_models(home, config, target="video")
    assert bad_target.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError) as missing_from:
        manifest.pull_models(home, config, target="text", from_dir=tmp_path / "nope")
    assert missing_from.value.code == "INVALID_ARGUMENT"
    parent = tmp_path / "incomplete"
    _write_model(parent / text_name, "text")
    with pytest.raises(CubbyError) as no_image:
        manifest.pull_models(home, config, target="all", from_dir=parent)
    assert no_image.value.code == "INVALID_ARGUMENT" and "子目录" in no_image.value.message

    valid_source = tmp_path / "valid_source"
    _write_model(valid_source, "text")
    manifest.pull_models(home, config, target="text", from_dir=valid_source)
    destination = home / "models" / text_name
    before = (destination / "model.onnx").read_bytes()
    broken_source = tmp_path / "broken_source"
    broken_source.mkdir()
    (broken_source / "model.onnx").write_bytes(MINIMAL_ONNX)
    with pytest.raises(CubbyError) as incomplete:
        manifest.pull_models(home, config, target="text", from_dir=broken_source)
    assert incomplete.value.code == "MODEL_UNAVAILABLE" and "缺少" in incomplete.value.message
    assert (destination / "model.onnx").read_bytes() == before


def test_pull_remote_fallback_and_all_sources_failed(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    config = _config(tmp_path)
    text_name, image_name = config.vector.text_model, config.vector.image_model
    home = tmp_path / "home"
    monkeypatch.setattr(manifest, "DOWNLOAD_RETRY_DELAY_SECONDS", 0)
    calls: list[str] = []

    def fake_download(url: str, target: Path) -> None:
        calls.append(url)
        if "huggingface.co" in url:
            raise RuntimeError("blocked")
        if target.name == "model.onnx":
            target.write_bytes(MINIMAL_ONNX)
        else:
            target.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(manifest, "_download_file", fake_download)
    result = manifest.pull_models(home, config, target="text")
    assert result["models"][text_name]["source"] == "hf-mirror"
    assert len([call for call in calls if "huggingface.co" in call and call.endswith("model.onnx")]) == 2

    monkeypatch.setattr(manifest, "_download_file", lambda url, target: (_ for _ in ()).throw(RuntimeError("down")))
    with pytest.raises(CubbyError) as failed:
        manifest.pull_models(home, config, target="image")
    assert failed.value.code == "MODEL_UNAVAILABLE"
    details = failed.value.details
    assert isinstance(details, dict) and len(details["sources"]) == 2
    assert not (home / "models" / image_name).exists()


def test_download_file_and_retry_with_fake_response(tmp_path: Path, monkeypatch: Any) -> None:
    target = tmp_path / "file.bin"

    class _Response:
        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self, size: int = -1) -> bytes:
            if not self._data:
                return b""
            chunk, self._data = self._data[:size], self._data[size:]
            return chunk

        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr(manifest.urllib.request, "urlopen", lambda request, timeout: _Response(b"payload"))
    manifest._download_file("https://example.invalid/file", target)
    assert target.read_bytes() == b"payload"

    monkeypatch.setattr(manifest.urllib.request, "urlopen", lambda request, timeout: _Response(b""))
    with pytest.raises(RuntimeError):
        manifest._download_file("https://example.invalid/empty", target)
    assert not target.exists()

    def bad_urlopen(request: Any, timeout: int) -> Any:
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(manifest.urllib.request, "urlopen", bad_urlopen)
    attempts = 0

    def counting_download(url: str, destination: Path) -> None:
        nonlocal attempts
        attempts += 1
        raise RuntimeError(f"fail-{attempts}")

    monkeypatch.setattr(manifest, "_download_file", counting_download)
    monkeypatch.setattr(manifest, "DOWNLOAD_RETRY_DELAY_SECONDS", 0)
    with pytest.raises(RuntimeError) as retry_error:
        manifest._download_with_retry("https://example.invalid/x", target)
    assert attempts == manifest.DOWNLOAD_ATTEMPTS_PER_SOURCE and "fail-2" in str(retry_error.value)


def test_install_directory_atomic_swap_and_error_paths(tmp_path: Path, monkeypatch: Any) -> None:
    destination = tmp_path / "dest"
    destination.mkdir()
    (destination / "old.txt").write_text("old", encoding="utf-8")
    temp = tmp_path / "temp"
    temp.mkdir()
    (temp / "new.txt").write_text("new", encoding="utf-8")
    manifest._install_directory(temp, destination)
    assert (destination / "new.txt").read_text(encoding="utf-8") == "new"
    assert not any(path.name.startswith(".dest.bak-") for path in tmp_path.iterdir())

    real_replace = manifest.os.replace

    def fail_first(source: Any, target: Any) -> None:
        raise OSError("locked")

    monkeypatch.setattr(manifest.os, "replace", fail_first)
    temp2 = tmp_path / "temp2"
    temp2.mkdir()
    with pytest.raises(CubbyError) as first_error:
        manifest._install_directory(temp2, destination)
    assert first_error.value.code == "STORAGE_ERROR"

    calls = {"count": 0}

    def fail_second(source: Any, target: Any) -> None:
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("no space")
        real_replace(source, target)

    monkeypatch.setattr(manifest.os, "replace", fail_second)
    temp3 = tmp_path / "temp3"
    temp3.mkdir()
    (temp3 / "x.txt").write_text("x", encoding="utf-8")
    with pytest.raises(CubbyError) as second_error:
        manifest._install_directory(temp3, destination)
    assert second_error.value.code == "STORAGE_ERROR"
    assert (destination / "new.txt").exists()
