"""模型可插拔单元/旅程测试：自定义模型卡拉取、列表、provider 状态与 CLI（docs/05 §4）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cubby_library.config import Config, load_config
from cubby_library.embedding import manifest, model_files, provider
from cubby_library.embedding.model_cards import ModelCard
from cubby_library.embedding.provider import EncoderProvider, inspect_models
from cubby_library.errors import CubbyError
from cubby_library.interfaces.cli import main
from tests.fake_encoders import FakeTextEncoder
from tests.helpers import make_home

MINIMAL_ONNX = b"\x08\x07\x12\x04test\x3a\x02\x0a\x00"


def _config(tmp_path: Path, config: dict[str, Any] | None = None, *, subdir: str = "home") -> Config:
    root = tmp_path / subdir
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "cubby.json").write_text(json.dumps(config or {}), encoding="utf-8")
    return load_config(root, env={})


def _custom_card(name: str, **overrides: Any) -> dict[str, Any]:
    card: dict[str, Any] = {
        "schema": 1,
        "name": name,
        "modality": "text",
        "arch": "bert-mean",
        "dim": 16,
        "max_tokens": 256,
        "pooling": "cls",
        "query_prefix": "query: ",
        "passage_prefix": "passage: ",
        "file_groups": [["model.onnx", "tokenizer.json"]],
        "description": "自定义测试模型",
    }
    card.update(overrides)
    return card


def _write_custom_source(folder: Path, name: str, **overrides: Any) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "model.json").write_text(
        json.dumps(_custom_card(name, **overrides), ensure_ascii=False), encoding="utf-8"
    )
    (folder / "model.onnx").write_bytes(MINIMAL_ONNX)
    (folder / "tokenizer.json").write_text("{}", encoding="utf-8")


def _write_builtin_source(folder: Path, kind: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if kind == "text":
        (folder / "model.onnx").write_bytes(MINIMAL_ONNX)
        (folder / "tokenizer.json").write_text("{}", encoding="utf-8")
        return
    (folder / "model_quantized.onnx").write_bytes(MINIMAL_ONNX)
    (folder / "tokenizer.json").write_text("{}", encoding="utf-8")
    (folder / "preprocessor_config.json").write_text("{}", encoding="utf-8")


def test_pull_custom_model_copy_card_and_provider_loads_card_params(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    monkeypatch.setattr(provider, "missing_runtime_dependencies", lambda: [])
    config = _config(tmp_path, {"vector": {"text_model": "my-text"}})
    home = tmp_path / "home"
    staging = tmp_path / "staging"
    _write_custom_source(staging, "my-text")

    result = manifest.pull_models(home, config, target="my-text", from_dir=staging)
    item = result["models"]["my-text"]
    assert item["action"] == "pulled" and item["modality"] == "text"
    assert (home / "models" / "my-text" / "model.json").is_file()
    assert (home / "models" / "my-text" / "model.onnx").is_file()

    assert inspect_models(home, config)["text"].available is True
    captured: dict[str, Any] = {}

    def fake_text_encoder(path: Path, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return FakeTextEncoder(kwargs["model_name"])

    monkeypatch.setattr(provider, "OnnxTextEncoder", fake_text_encoder)
    prov = EncoderProvider(home, config)
    assert isinstance(prov.text_encoder(), FakeTextEncoder)
    assert captured["model_name"] == "my-text"
    assert captured["pooling"] == "cls" and captured["max_tokens"] == 256
    assert captured["query_prefix"] == "query: " and captured["passage_prefix"] == "passage: "
    assert captured["hash_key"].startswith("my-text#")


def test_pull_custom_model_without_card_or_with_mismatched_card_fails(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    config = _config(tmp_path)
    home = tmp_path / "home"
    no_card = tmp_path / "no_card"
    _write_builtin_source(no_card, "text")
    with pytest.raises(CubbyError) as missing_card:
        manifest.pull_models(home, config, target="my-text", from_dir=no_card)
    assert missing_card.value.code == "MODEL_UNAVAILABLE"
    assert "缺少模型卡" in missing_card.value.message and "docs/05" in (missing_card.value.hint or "")
    assert not (home / "models" / "my-text").exists()

    wrong_name = tmp_path / "wrong_name"
    _write_custom_source(wrong_name, "other-name")
    with pytest.raises(CubbyError) as mismatch:
        manifest.pull_models(home, config, target="my-text", from_dir=wrong_name)
    assert mismatch.value.code == "MODEL_UNAVAILABLE" and "不一致" in mismatch.value.message

    with pytest.raises(CubbyError) as unknown:
        manifest.pull_models(home, config, target="never-heard-of")
    assert unknown.value.code == "INVALID_ARGUMENT" and "未知模型" in unknown.value.message


def test_pull_builtin_by_name_and_target_guards(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    config = _config(tmp_path)
    home = tmp_path / "home"
    source = tmp_path / "e5"
    _write_builtin_source(source, "text")
    result = manifest.pull_models(home, config, target="multilingual-e5-small", from_dir=source)
    item = result["models"]["multilingual-e5-small"]
    assert item["modality"] == "text" and item["name"] == "multilingual-e5-small"
    assert (home / "models" / "multilingual-e5-small" / "model.onnx").is_file()

    with pytest.raises(CubbyError) as unsafe:
        manifest.pull_models(home, config, target="../escape")
    assert unsafe.value.code == "INVALID_ARGUMENT" and "模型名称非法" in unsafe.value.message

    same = _config(tmp_path, {"vector": {"text_model": "same", "image_model": "same"}}, subdir="same")
    with pytest.raises(CubbyError) as duplicate:
        manifest.pull_models(tmp_path / "same", same, target="all")
    assert duplicate.value.code == "INVALID_ARGUMENT" and "不能同名" in duplicate.value.message


def test_custom_card_without_sources_needs_local_from(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    config = _config(tmp_path, {"vector": {"text_model": "local-only"}})
    home = tmp_path / "home"
    folder = home / "models" / "local-only"
    folder.mkdir(parents=True)
    (folder / "model.json").write_text(json.dumps(_custom_card("local-only")), encoding="utf-8")
    with pytest.raises(CubbyError) as no_source:
        manifest.pull_models(home, config, target="local-only")
    assert no_source.value.code == "MODEL_UNAVAILABLE" and "未声明下载源" in no_source.value.message
    assert "local-only" in (no_source.value.hint or "")

    staging = tmp_path / "staging"
    _write_custom_source(staging, "local-only")
    pulled = manifest.pull_models(home, config, target="text", from_dir=staging)
    assert pulled["models"]["local-only"]["action"] == "pulled"
    assert json.loads((folder / "model.json").read_text(encoding="utf-8"))["name"] == "local-only"


def test_custom_card_online_pull_uses_card_sources_and_downloads(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    config = _config(tmp_path, {"vector": {"text_model": "online-custom"}})
    home = tmp_path / "home"
    folder = home / "models" / "online-custom"
    folder.mkdir(parents=True)
    card = _custom_card(
        "online-custom",
        sources=[{"name": "local-http", "base_url": "https://models.example/api/"}],
        downloads=[
            {"remote_path": "v1/model.onnx", "filename": "model.onnx"},
            {"remote_path": "v1/tokenizer.json", "filename": "tokenizer.json"},
        ],
    )
    (folder / "model.json").write_text(json.dumps(card), encoding="utf-8")
    calls: list[str] = []

    def fake_download(url: str, target: Path) -> None:
        calls.append(url)
        if target.name.endswith(".onnx"):
            target.write_bytes(MINIMAL_ONNX)
        else:
            target.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(manifest, "_download_file", fake_download)
    result = manifest.pull_models(home, config, target="online-custom")
    assert result["models"]["online-custom"]["source"] == "local-http"
    assert calls == ["https://models.example/api/v1/model.onnx", "https://models.example/api/v1/tokenizer.json"]
    assert (folder / "model.json").is_file() and (folder / "model.onnx").is_file()


def test_list_models_reports_builtin_custom_installed_and_invalid(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    config = _config(tmp_path, {"vector": {"text_model": "my-text"}})
    home = tmp_path / "home"
    models_root = home / "models"
    _write_builtin_source(models_root / "bge-small-zh-v1.5", "text")
    staging = tmp_path / "staging"
    _write_custom_source(staging, "my-text")
    manifest.pull_models(home, config, target="my-text", from_dir=staging)
    broken = models_root / "broken"
    broken.mkdir(parents=True)
    (broken / "model.json").write_text("{bad", encoding="utf-8")
    (models_root / "junk-dir").mkdir()

    result = manifest.list_models(home, config)
    entries = result["models"]
    assert isinstance(entries, list)
    by_name = {entry["name"]: entry for entry in entries}
    assert "junk-dir" not in by_name
    bge = by_name["bge-small-zh-v1.5"]
    assert bge["builtin"] is True and bge["installed"] is True and bge["configured"] is None
    clip = by_name["chinese-clip-vit-b16"]
    assert clip["installed"] is False and clip["configured"] == "image" and clip["online_pull"] is True
    custom = by_name["my-text"]
    assert custom["builtin"] is False and custom["installed"] is True and custom["configured"] == "text"
    assert custom["arch"] == "bert-mean" and custom["dim"] == 16 and custom["online_pull"] is False
    assert by_name["broken"]["error"].startswith("模型卡")
    assert by_name["broken"]["installed"] is False and by_name["broken"]["builtin"] is False


def test_cli_models_list_and_custom_pull(tmp_path: Path, capsys: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    home = make_home(tmp_path, {"vector": {"text_model": "my-text"}})
    staging = tmp_path / "staging"
    _write_custom_source(staging, "my-text")

    code = main(["models", "list", "--json", "--home", str(home)])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0 and payload["ok"] is True
    names = [entry["name"] for entry in payload["models"]]
    assert "my-text" not in names and "bge-small-zh-v1.5" in names

    code = main(["models", "pull", "my-text", "--from", str(staging), "--home", str(home)])
    captured = capsys.readouterr()
    assert code == 0 and "文本模型已拉取：my-text" in captured.out

    code = main(["models", "list", "--home", str(home)])
    captured = capsys.readouterr()
    assert code == 0 and "[文本] my-text" in captured.out and "当前使用（text）" in captured.out
    assert "自定义模型" in captured.out and "内置模型" in captured.out
    assert "当前配置：文本模型=my-text，图像模型=chinese-clip-vit-b16" in captured.out

    code = main(["models", "pull", "not-exist", "--home", str(home)])
    captured = capsys.readouterr()
    assert code == 1 and "未知模型" in captured.err


def test_provider_card_failure_branches(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(provider, "missing_runtime_dependencies", lambda: [])
    home = tmp_path / "home"
    config = _config(tmp_path, {"vector": {"text_model": "custom-missing"}})
    info = inspect_models(home, config)["text"]
    assert info.available is False and "未找到模型卡" in info.reason and "model.json" in info.hint

    folder = home / "models" / "custom-missing"
    folder.mkdir(parents=True)
    (folder / "model.json").write_text("{bad", encoding="utf-8")
    info = inspect_models(home, config)["text"]
    assert info.available is False and "无法读取" in info.reason

    image_card = _custom_card(
        "custom-missing", modality="image", arch="clip", pooling="none", query_prefix="", passage_prefix=""
    )
    (folder / "model.json").write_text(json.dumps(image_card), encoding="utf-8")
    info = inspect_models(home, config)["text"]
    assert info.available is False and "模态" in info.reason

    image_config = _config(
        tmp_path,
        {"vector": {"text_model": "custom-missing", "image_model": "custom-missing"}},
        subdir="mixed",
    )
    with pytest.raises(CubbyError):
        manifest.pull_models(tmp_path / "mixed", image_config, target="all")


def test_builders_reject_wrong_arch_and_errors_are_mapped(tmp_path: Path, monkeypatch: Any) -> None:
    wrong_text = ModelCard(name="w", modality="text", arch="clip", dim=512, max_tokens=52, file_groups=(("a",),))
    with pytest.raises(CubbyError) as text_error:
        provider._build_text_encoder(wrong_text, tmp_path)
    assert text_error.value.code == "MODEL_UNAVAILABLE" and "不支持架构" in text_error.value.message
    assert "bert-mean" in (text_error.value.hint or "")
    wrong_image = ModelCard(name="w", modality="image", arch="bert-mean", dim=512, max_tokens=52, file_groups=(("a",),))
    with pytest.raises(CubbyError) as image_error:
        provider._build_image_encoder(wrong_image, tmp_path)
    assert image_error.value.code == "MODEL_UNAVAILABLE" and "不支持架构" in image_error.value.message
    assert "clip" in (image_error.value.hint or "")

    calls: list[str] = []

    def fake_resolve(name: str, folder: Path) -> ModelCard:
        calls.append(name)
        return ModelCard(name=name, modality="text", arch="bert-mean", dim=1, max_tokens=1, file_groups=(("a",),))

    monkeypatch.setattr(provider, "resolve_card", fake_resolve)
    encoder, info = provider._load_model_encoder("image", "x", tmp_path, provider._build_image_encoder)
    assert encoder is None and info.available is False and "模态" in info.reason
    assert calls == ["x"]

    def broken_resolve(name: str, folder: Path) -> ModelCard:
        raise RuntimeError("loader exploded")

    monkeypatch.setattr(provider, "resolve_card", broken_resolve)
    encoder, info = provider._load_model_encoder("text", "x", tmp_path, provider._build_text_encoder)
    assert encoder is None and info.available is False and "loader exploded" in info.reason
