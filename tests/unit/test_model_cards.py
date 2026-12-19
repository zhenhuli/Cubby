"""模型卡（model.json）解析校验、内置注册表与编码辅助单元测试（docs/05 §4）。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from cubby_library.embedding import encoders
from cubby_library.embedding.model_cards import (
    ModelCard,
    builtin_card,
    builtin_cards,
    card_from_dict,
    is_safe_model_name,
    missing_files,
    read_card,
    resolve_card,
    select_file_group,
)
from cubby_library.errors import CubbyError


def _raw(**overrides: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "schema": 1,
        "name": "custom-text",
        "modality": "text",
        "arch": "bert-mean",
        "dim": 384,
        "max_tokens": 512,
        "pooling": "mean",
        "query_prefix": "query: ",
        "passage_prefix": "passage: ",
        "file_groups": [["model.onnx", "tokenizer.json"]],
        "sources": [{"name": "mirror", "base_url": "https://example.com/models/"}],
        "downloads": [
            {"remote_path": "onnx/model.onnx", "filename": "model.onnx"},
            {"remote_path": "tokenizer.json", "filename": "tokenizer.json"},
        ],
        "description": "自定义文本模型",
    }
    raw.update(overrides)
    return raw


def _image_raw(**overrides: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "schema": 1,
        "name": "custom-clip",
        "modality": "image",
        "arch": "clip",
        "dim": 512,
        "max_tokens": 52,
        "file_groups": [
            ["model_quantized.onnx", "tokenizer.json", "preprocessor_config.json"],
            ["vision_model.onnx", "text_model.onnx", "tokenizer.json", "preprocessor_config.json"],
        ],
    }
    raw.update(overrides)
    return raw


def _card_dict(card: ModelCard) -> dict[str, Any]:
    return {
        "schema": 1,
        "name": card.name,
        "modality": card.modality,
        "arch": card.arch,
        "dim": card.dim,
        "max_tokens": card.max_tokens,
        "pooling": card.pooling,
        "query_prefix": card.query_prefix,
        "passage_prefix": card.passage_prefix,
        "file_groups": [list(group) for group in card.file_groups],
        "sources": [{"name": source.name, "base_url": source.base_url} for source in card.sources],
        "downloads": [{"remote_path": item.remote_path, "filename": item.filename} for item in card.downloads],
        "description": card.description,
    }


def test_card_from_dict_parses_full_text_card() -> None:
    card = card_from_dict(_raw(), expected_name="custom-text")
    assert (card.name, card.modality, card.arch) == ("custom-text", "text", "bert-mean")
    assert (card.dim, card.max_tokens, card.pooling) == (384, 512, "mean")
    assert card.query_prefix == "query: " and card.passage_prefix == "passage: "
    assert card.file_groups == (("model.onnx", "tokenizer.json"),)
    assert card.sources[0].base_url == "https://example.com/models"
    assert [item.filename for item in card.downloads] == ["model.onnx", "tokenizer.json"]
    assert card.description == "自定义文本模型"
    assert len(card.fingerprint) == 16
    assert card.hash_key == f"custom-text#{card.fingerprint}"


def test_card_from_dict_applies_modality_defaults() -> None:
    text_raw = _raw()
    for key in ("pooling", "query_prefix", "passage_prefix", "sources", "downloads", "description"):
        text_raw.pop(key)
    text_card = card_from_dict(text_raw)
    assert text_card.pooling == "mean" and text_card.query_prefix == "" and text_card.sources == ()
    assert text_card.description == ""
    image_card = card_from_dict(_image_raw())
    assert image_card.pooling == "none" and image_card.sources == () and image_card.downloads == ()


@pytest.mark.parametrize(
    ("patch", "expected"),
    [
        ({"schema": 2}, "schema 必须为 1"),
        ({"schema": True}, "schema 必须为 1"),
        ({"name": "a/b"}, "name 非法"),
        ({"name": "../x"}, "name 非法"),
        ({"name": ""}, "name 非法"),
        ({"name": 5}, "name 非法"),
        ({"modality": "audio"}, "modality 只能是 text 或 image"),
        ({"arch": "resnet"}, "不支持的模型架构"),
        ({"arch": "clip"}, "与 modality text 不匹配"),
        ({"dim": 0}, "dim 必须是正整数"),
        ({"dim": True}, "dim 必须是正整数"),
        ({"dim": "512"}, "dim 必须是正整数"),
        ({"max_tokens": 0}, "max_tokens 必须是正整数"),
        ({"max_tokens": False}, "max_tokens 必须是正整数"),
        ({"pooling": "max"}, "pooling 只能是 mean 或 cls"),
        ({"query_prefix": 1}, "query_prefix / passage_prefix 必须是字符串"),
        ({"passage_prefix": []}, "query_prefix / passage_prefix 必须是字符串"),
        ({"file_groups": []}, "file_groups 必须是非空的分组列表"),
        ({"file_groups": "x"}, "file_groups 必须是非空的分组列表"),
        ({"file_groups": [[]]}, "每组必须是非空文件名列表"),
        ({"file_groups": [["../x.onnx"]]}, "文件路径非法"),
        ({"file_groups": [["model.json"]]}, "不能包含 model.json"),
        ({"file_groups": [["a.onnx", "a.onnx"]]}, "文件名重复"),
        ({"sources": "bad"}, "sources 必须是列表"),
        ({"sources": ["bad"]}, "sources 每项必须是对象"),
        ({"sources": [{"name": "", "base_url": "https://x"}]}, "sources[].name"),
        ({"sources": [{"name": "x", "base_url": "ftp://x"}]}, "base_url 必须以 http"),
        ({"downloads": "bad"}, "downloads 必须是列表"),
        ({"downloads": ["bad"]}, "downloads 每项必须是对象"),
        ({"downloads": [{"remote_path": "../x", "filename": "model.onnx"}]}, "remote_path 非法"),
        ({"downloads": [{"remote_path": "onnx/model.onnx", "filename": "other.onnx"}]}, "不在 file_groups 中"),
        ({"description": 5}, "description 必须是字符串"),
        ({"unexpected": 1}, "未知字段"),
    ],
)
def test_card_from_dict_rejects_invalid_text_fields(patch: dict[str, Any], expected: str) -> None:
    with pytest.raises(CubbyError) as error:
        card_from_dict(_raw(**patch))
    assert error.value.code == "MODEL_UNAVAILABLE" and expected in error.value.message


def test_card_from_dict_rejects_invalid_container_and_image_fields() -> None:
    with pytest.raises(CubbyError) as not_object:
        card_from_dict(["not", "object"])
    assert "顶层必须是 JSON 对象" in not_object.value.message
    missing_raw = _raw()
    del missing_raw["file_groups"]
    with pytest.raises(CubbyError) as missing:
        card_from_dict(missing_raw)
    assert "缺少必填字段：file_groups" in missing.value.message
    with pytest.raises(CubbyError) as mismatch:
        card_from_dict(_raw(), expected_name="other-name")
    assert "不一致" in mismatch.value.message

    for patch, expected in (
        ({"pooling": "mean"}, "pooling 只能为 none"),
        ({"passage_prefix": "passage: "}, "不支持 passage_prefix"),
        ({"arch": "bert-mean"}, "与 modality image 不匹配"),
        ({"downloads": [{"remote_path": "a", "filename": "a.onnx"}]}, "不在 file_groups 中"),
    ):
        with pytest.raises(CubbyError) as error:
            card_from_dict(_image_raw(**patch))
        assert expected in error.value.message


def test_fingerprint_changes_with_encoding_parameters() -> None:
    base = card_from_dict(_raw())
    assert card_from_dict(_raw()).fingerprint == base.fingerprint
    for patch in (
        {"query_prefix": "q: "},
        {"passage_prefix": "p: "},
        {"dim": 512},
        {"max_tokens": 256},
        {"pooling": "cls"},
        {"arch": "clip"},
    ):
        raw = _image_raw(**patch) if patch.get("arch") == "clip" else _raw(**patch)
        changed = card_from_dict(raw)
        assert changed.fingerprint != base.fingerprint
        assert changed.hash_key.startswith(f"{changed.name}#")


def test_builtin_registry_cards_round_trip() -> None:
    cards = {card.name: card for card in builtin_cards()}
    assert {"bge-small-zh-v1.5", "chinese-clip-vit-b16", "multilingual-e5-small", "bge-m3"} <= set(cards)
    for card in cards.values():
        parsed = card_from_dict(_card_dict(card), expected_name=card.name)
        assert parsed == card
        known = {name for group in card.file_groups for name in group}
        assert card.downloads and all(item.filename in known for item in card.downloads)
        assert card.sources and all(source.base_url.startswith("https://") for source in card.sources)
    e5 = cards["multilingual-e5-small"]
    assert (e5.dim, e5.query_prefix, e5.passage_prefix) == (384, "query: ", "passage: ")
    m3 = cards["bge-m3"]
    assert (m3.dim, m3.max_tokens, m3.pooling) == (1024, 8192, "cls")
    assert builtin_card("bge-small-zh-v1.5") is cards["bge-small-zh-v1.5"]
    assert builtin_card("not-a-model") is None


def test_is_safe_model_name_rules() -> None:
    for good in ("bge-small-zh-v1.5", "multilingual_e5-small", "custom"):
        assert is_safe_model_name(good) is True
    for bad in ("", ".", "..", "../x", "a/b", "a\\b", "c:model", "a..b"):
        assert is_safe_model_name(bad) is False


def test_read_card_and_resolve_card_prefers_folder_then_builtin(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert read_card(empty) is None
    assert resolve_card("bge-small-zh-v1.5", empty).name == "bge-small-zh-v1.5"
    with pytest.raises(CubbyError) as missing:
        resolve_card("my-custom", empty)
    assert "未找到模型卡" in missing.value.message and "cubby models list" in (missing.value.hint or "")

    folder = tmp_path / "custom"
    folder.mkdir()
    (folder / "model.json").write_text(json.dumps(_raw(name="custom")), encoding="utf-8")
    card = resolve_card("custom", folder)
    assert card.name == "custom" and card.query_prefix == "query: "

    override = tmp_path / "bge-small-zh-v1.5"
    override.mkdir()
    (override / "model.json").write_text(json.dumps(_raw(name="bge-small-zh-v1.5", pooling="cls")), encoding="utf-8")
    assert resolve_card("bge-small-zh-v1.5", override).pooling == "cls"

    (folder / "model.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(CubbyError) as broken:
        read_card(folder)
    assert "无法读取或不是合法 JSON" in broken.value.message
    (folder / "model.json").write_text(json.dumps(_raw(name="other")), encoding="utf-8")
    with pytest.raises(CubbyError) as mismatch:
        read_card(folder, expected_name="custom")
    assert "不一致" in mismatch.value.message


def test_select_file_group_and_missing_files(tmp_path: Path) -> None:
    raw = _image_raw()
    card = card_from_dict(raw)
    folder = tmp_path / "img"
    folder.mkdir()
    assert select_file_group(card, folder) == tuple(raw["file_groups"][0])
    assert missing_files(card, folder) == ["model_quantized.onnx", "tokenizer.json", "preprocessor_config.json"]
    (folder / "vision_model.onnx").write_bytes(b"x")
    (folder / "text_model.onnx").write_bytes(b"x")
    (folder / "tokenizer.json").write_text("{}", encoding="utf-8")
    assert select_file_group(card, folder) == tuple(raw["file_groups"][1])
    assert missing_files(card, folder) == ["preprocessor_config.json"]
    (folder / "preprocessor_config.json").write_text("{}", encoding="utf-8")
    assert missing_files(card, folder) == []
    (folder / "model_quantized.onnx").write_bytes(b"x")
    assert select_file_group(card, folder) == tuple(raw["file_groups"][0])


def test_extract_embedding_pooling_mean_and_cls() -> None:
    output = np.zeros((1, 3, 2), dtype=np.float32)
    output[0, 0] = [3.0, 0.0]
    output[0, 1] = [0.0, 4.0]
    output[0, 2] = [6.0, 8.0]
    attention = np.array([[1, 1, 0]], dtype=np.int64)
    mean_vec = encoders._extract_embedding(output, attention, pooling="mean")
    assert np.allclose(mean_vec, [[0.6, 0.8]])
    cls_vec = encoders._extract_embedding(output, attention, pooling="cls")
    assert np.allclose(cls_vec, [[1.0, 0.0]])
    pooled = np.array([[3.0, 4.0]], dtype=np.float32)
    assert np.allclose(encoders._extract_embedding(pooled, None, pooling="cls"), [[0.6, 0.8]])


class _BareEncoder:
    model_name = "bare"

    def __init__(self) -> None:
        self.seen: list[str] = []

    def encode_texts(self, texts: Sequence[str]) -> np.ndarray[Any, np.dtype[np.float32]]:
        self.seen.extend(texts)
        return np.ones((len(texts), 2), dtype=np.float32)


class _PrefixedEncoder(_BareEncoder):
    query_prefix = "query: "
    passage_prefix = "passage: "
    hash_key = "bare#fp"


def test_encode_query_and_passage_apply_prefixes_with_fake_fallback() -> None:
    bare = _BareEncoder()
    assert encoders.encode_query(bare, "橘猫").shape == (1, 2)
    assert encoders.encode_passage(bare, "窗台").shape == (1, 2)
    assert bare.seen == ["橘猫", "窗台"]
    assert encoders.encoder_hash_key(bare) == "bare"
    prefixed = _PrefixedEncoder()
    encoders.encode_query(prefixed, "q")
    encoders.encode_passage(prefixed, "p")
    assert prefixed.seen == ["query: q", "passage: p"]
    assert encoders.encoder_hash_key(prefixed) == "bare#fp"


def test_onnx_text_encoder_accepts_card_params_and_rejects_bad_pooling(tmp_path: Path, monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}

    class _Tokenizer:
        def __init__(self, path: Path, *, max_length: int) -> None:
            seen["max_length"] = max_length

    class _Output:
        name = "last_hidden_state"

    class _Session:
        def get_outputs(self) -> list[_Output]:
            return [_Output()]

    monkeypatch.setattr(encoders, "HFTokenizer", _Tokenizer)
    monkeypatch.setattr(encoders, "create_onnx_session", lambda path: _Session())
    encoder = encoders.OnnxTextEncoder(
        tmp_path,
        model_name="m",
        max_tokens=1024,
        pooling="cls",
        query_prefix="q: ",
        passage_prefix="p: ",
        hash_key="m#x",
    )
    assert seen["max_length"] == 1024
    assert (encoder.pooling, encoder.hash_key) == ("cls", "m#x")
    assert (encoder.query_prefix, encoder.passage_prefix) == ("q: ", "p: ")
    with pytest.raises(CubbyError) as bad:
        encoders.OnnxTextEncoder(tmp_path, model_name="m", pooling="max")
    assert bad.value.code == "MODEL_UNAVAILABLE" and "池化方式" in bad.value.message
