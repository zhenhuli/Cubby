"""阶段 4 单元测试：文本拼装、模型可用性/Provider 与编码器（docs/05 §1、§4）。"""

from __future__ import annotations

import importlib
import json
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from cubby_library.config import Config, load_config
from cubby_library.embedding import encoders, provider
from cubby_library.embedding.compose import (
    AUDIO_ORDER,
    IMAGE_ORDER,
    VIDEO_ORDER,
    VOICE_ORDER,
    compose_text,
    image_source_hash,
    image_source_key,
    text_hash,
)
from cubby_library.embedding.provider import EncoderProvider, EncoderSet, ModelInfo, VectorStates, inspect_models
from cubby_library.errors import CubbyError
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder


def _config(tmp_path: Path, **overrides: Any) -> Config:
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    raw: dict[str, Any] = {"server": {"open_browser": False}}
    if overrides:
        raw["vector"] = overrides
    (tmp_path / "config" / "cubby.json").write_text(json.dumps(raw), encoding="utf-8")
    return load_config(tmp_path, env={})


def _write_tokenizer(path: Path) -> None:
    from tokenizers import Tokenizer
    from tokenizers.models import WordPiece
    from tokenizers.pre_tokenizers import Whitespace

    tokenizer = Tokenizer(
        WordPiece(
            {
                "[PAD]": 0,
                "[UNK]": 100,
                "[CLS]": 101,
                "[SEP]": 102,
                "a": 200,
                "b": 201,
                "##b": 202,
            },
            unk_token="[UNK]",
            continuing_subword_prefix="##",
        )
    )
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.save(str(path))


def _base_values(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "media_type": "image",
        "category": "",
        "caption": "标题",
        "description": "描述",
        "extra_keywords": ["kw1", "kw2"],
        "attributes": {"色调": "暖", "景别": "中景"},
        "transcript": "不应进入图片",
    }
    values.update(overrides)
    return values


def test_compose_orders_for_all_media_types() -> None:
    tags = ["猫", "窗边"]
    image_text = compose_text(_base_values(), tags)
    assert image_text == "标题\n猫 窗边\nkw1 kw2\n描述\n景别：中景；色调：暖"
    assert "不应进入" not in image_text
    video_text = compose_text(_base_values(media_type="video", category="clip", transcript="对白"), tags)
    video_lines = video_text.split("\n")
    assert video_lines[4] == "对白" and video_lines[5] == "景别：中景；色调：暖" and video_lines[-1] == "视频片段"
    bgm_text = compose_text(_base_values(media_type="audio", category="bgm"), tags)
    assert bgm_text == "标题\n猫 窗边\nkw1 kw2\n描述\n景别：中景；色调：暖\n背景音乐"
    voice_text = compose_text(_base_values(media_type="audio", category="voice", transcript="逐字稿"), tags)
    assert voice_text == "标题\n逐字稿\n描述\n猫 窗边\nkw1 kw2\n景别：中景；色调：暖\n语音"
    raw_text = compose_text(_base_values(media_type="audio", category="sfx"), tags)
    assert raw_text.endswith("音效")
    unknown_category = compose_text(_base_values(media_type="audio", category="自定义"), tags)
    assert unknown_category.endswith("自定义")
    assert IMAGE_ORDER[0] == "caption" and VIDEO_ORDER[-1] == "category" and AUDIO_ORDER[-1] == "category"
    assert VOICE_ORDER[:2] == ("caption", "transcript")


def test_compose_quotas_and_total_limit() -> None:
    long = "长" * 600
    image_text = compose_text(
        _base_values(caption=long, description=long, extra_keywords=[long], attributes={"k": long}), [long, long]
    )
    lines = image_text.split("\n")
    assert [len(line) for line in lines] == [120, 100, 60, 217]
    assert len(image_text) == 500
    only_caption = compose_text(_base_values(caption=long, description="", extra_keywords=[], attributes={}), [])
    assert len(only_caption) == 120
    only_description = compose_text(_base_values(caption="", description=long, extra_keywords=[], attributes={}), [])
    assert len(only_description) == 220
    only_attributes = compose_text(
        _base_values(caption="", description="", extra_keywords=[], attributes={"k": long}), []
    )
    assert len(only_attributes) == 60
    voice_text = compose_text(_base_values(media_type="audio", category="voice", transcript=long, description=long), [])
    voice_lines = voice_text.split("\n")
    assert len(voice_lines[1]) == 220
    assert len(voice_lines[2]) == 180
    video_text = compose_text(_base_values(media_type="video", category="raw", transcript=long), [])
    video_lines = video_text.split("\n")
    assert len(video_lines[3]) == 120 and video_lines[4] == "景别：中景；色调：暖"
    assert video_text.endswith("原始素材")


def test_compose_handles_empty_and_odd_values() -> None:
    assert compose_text({}, []) == ""
    values = {
        "media_type": "image",
        "caption": "  多  空白  ",
        "tags": "ignored",
        "extra_keywords": [" ", "有效"],
        "attributes": {"空": "", "缺": None, "值": 123},
        "transcript": 123,
    }
    assert compose_text(values, [" ", "标签"]) == "多 空白\n标签\n有效\n值：123"
    assert compose_text({"media_type": "image", "extra_keywords": "bad", "attributes": []}, []) == ""
    no_attributes = compose_text({"media_type": "audio", "category": "bgm"}, [])
    assert "背景音乐" in no_attributes
    truncated = compose_text({"media_type": "image", "caption": "a" * 1000}, [])
    assert len(truncated) == 120


def test_hash_and_image_source_rules() -> None:
    first = text_hash("m1", "文本")
    assert first == text_hash("m1", "文本") and len(first) == 64
    assert first != text_hash("m2", "文本")
    assert image_source_key("image", "images/a.png", None) == "images/a.png"
    assert image_source_key("video", "videos/a.mp4", "previews/a.jpg") == "previews/a.jpg"
    assert image_source_key("video", "videos/a.mp4", None) is None
    assert image_source_key("audio", "audios/a.mp3", None) is None
    assert image_source_hash("clip", "k") != image_source_hash("clip2", "k")


def test_inspect_models_with_runtime_dependency_branches(tmp_path: Path, monkeypatch: Any) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr(provider, "missing_runtime_dependencies", lambda: [])
    models_dir = tmp_path / "models"
    (models_dir / config.vector.text_model).mkdir(parents=True)
    (models_dir / config.vector.text_model / "model.onnx").write_bytes(b"x")
    assert "tokenizer.json" in inspect_models(tmp_path, config)["text"].reason
    (models_dir / config.vector.text_model / "tokenizer.json").write_text("{}", encoding="utf-8")
    assert inspect_models(tmp_path, config)["text"].available is True
    image_dir = models_dir / config.vector.image_model
    image_dir.mkdir(parents=True)
    assert "model_quantized.onnx" in inspect_models(tmp_path, config)["image"].reason
    (image_dir / "vision_model.onnx").write_bytes(b"x")
    (image_dir / "text_model.onnx").write_bytes(b"x")
    assert "tokenizer.json" in inspect_models(tmp_path, config)["image"].reason
    (image_dir / "tokenizer.json").write_text("{}", encoding="utf-8")
    assert "preprocessor_config.json" in inspect_models(tmp_path, config)["image"].reason
    (image_dir / "preprocessor_config.json").write_text("{}", encoding="utf-8")
    assert inspect_models(tmp_path, config)["image"].available is True
    monkeypatch.setattr(provider, "missing_runtime_dependencies", lambda: ["onnxruntime", "tokenizers"])
    deps = inspect_models(tmp_path, config)["text"]
    assert deps.available is False and "onnxruntime" in deps.reason and "pip install" in deps.hint


def test_provider_injected_fake_and_mode_off(tmp_path: Path) -> None:
    config = _config(tmp_path)
    fake = EncoderSet(FakeTextEncoder(), FakeImageEncoder())
    prov = EncoderProvider(tmp_path, config, encoders=fake)
    assert prov.text_available() and prov.image_available()
    assert prov.text_encoder() is fake.text and prov.image_encoder() is fake.image
    assert prov.model_infos()["text"].to_dict()["name"] == config.vector.text_model
    prov.reload()
    assert prov.text_available() and prov.image_available()
    off = _config(tmp_path / "off", mode="off")
    (tmp_path / "off" / "config").mkdir(parents=True, exist_ok=True)
    off = load_config(tmp_path / "off", env={})
    off_provider = EncoderProvider(tmp_path / "off", off, encoders=fake)
    assert off_provider.text_available() is False
    assert "vector.mode=off" in off_provider.text_info().reason
    assert off_provider.image_encoder() is None


def test_provider_real_loading_success_and_failures(tmp_path: Path, monkeypatch: Any) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr(provider, "missing_runtime_dependencies", lambda: [])
    text_name = config.vector.text_model
    folder = tmp_path / "models" / text_name
    folder.mkdir(parents=True)
    (folder / "model.onnx").write_bytes(b"x")
    (folder / "tokenizer.json").write_text("{}", encoding="utf-8")
    loaded: list[str] = []

    def fake_text_encoder(path: Path, **kwargs: Any) -> Any:
        loaded.append(kwargs["model_name"])
        assert kwargs["hash_key"].startswith(f"{text_name}#")
        assert kwargs["pooling"] == "mean" and kwargs["max_tokens"] == 512
        return FakeTextEncoder(kwargs["model_name"])

    monkeypatch.setattr(provider, "OnnxTextEncoder", fake_text_encoder)
    prov = EncoderProvider(tmp_path, config)
    assert prov.text_available() is True and isinstance(prov.text_encoder(), FakeTextEncoder)
    assert loaded == [text_name]
    assert prov.text_encoder() is prov.text_encoder()

    monkeypatch.setattr(
        provider, "OnnxTextEncoder", lambda *a, **k: (_ for _ in ()).throw(CubbyError("MODEL_UNAVAILABLE", "坏模型"))
    )
    prov.reload()
    info = prov.text_info()
    assert info.available is False and "模型加载失败" in info.reason and info.hint

    monkeypatch.setattr(provider, "OnnxTextEncoder", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    prov.reload()
    assert "boom" in prov.text_info().reason

    image_name = config.vector.image_model
    image_folder = tmp_path / "models" / image_name
    image_folder.mkdir(parents=True)
    (image_folder / "model_quantized.onnx").write_bytes(b"x")
    (image_folder / "tokenizer.json").write_text("{}", encoding="utf-8")
    (image_folder / "preprocessor_config.json").write_text("{}", encoding="utf-8")

    def fake_image_encoder(path: Path, **kwargs: Any) -> Any:
        assert kwargs["hash_key"].startswith(f"{image_name}#") and kwargs["max_tokens"] == 52
        return FakeImageEncoder(kwargs["model_name"])

    monkeypatch.setattr(provider, "OnnxImageEncoder", fake_image_encoder)
    prov.reload()
    assert prov.image_available() is True and isinstance(prov.image_encoder(), FakeImageEncoder)

    monkeypatch.setattr(
        provider, "OnnxImageEncoder", lambda *a, **k: (_ for _ in ()).throw(CubbyError("MODEL_UNAVAILABLE", "坏图像"))
    )
    prov.reload()
    assert prov.image_info().available is False


def test_provider_lazy_load_is_thread_safe(tmp_path: Path, monkeypatch: Any) -> None:
    """回归：慢加载期间并发 text_info 不得命中半初始化状态（docs/07 并发安全）。"""
    config = _config(tmp_path)
    monkeypatch.setattr(provider, "missing_runtime_dependencies", lambda: [])
    text_name = config.vector.text_model
    folder = tmp_path / "models" / text_name
    folder.mkdir(parents=True)
    (folder / "model.onnx").write_bytes(b"x")
    (folder / "tokenizer.json").write_text("{}", encoding="utf-8")
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def slow_text_encoder(path: Path, **kwargs: Any) -> Any:
        calls.append(kwargs["model_name"])
        started.set()
        assert release.wait(5.0)
        return FakeTextEncoder(kwargs["model_name"])

    monkeypatch.setattr(provider, "OnnxTextEncoder", slow_text_encoder)
    prov = EncoderProvider(tmp_path, config)
    results: list[ModelInfo] = []
    errors: list[BaseException] = []

    def reader() -> None:
        try:
            results.append(prov.text_info())
        except BaseException as exc:  # 保留线程内失败供断言
            errors.append(exc)

    first = threading.Thread(target=reader)
    first.start()
    assert started.wait(5.0)
    second = threading.Thread(target=reader)
    second.start()
    second.join(timeout=0.3)
    release.set()
    first.join(timeout=5.0)
    second.join(timeout=5.0)
    assert not errors
    assert len(results) == 2 and all(item.available and item.name == text_name for item in results)
    assert calls == [text_name]
    assert isinstance(prov.text_encoder(), FakeTextEncoder)


def test_vector_states_and_status_combinations(tmp_path: Path, monkeypatch: Any) -> None:
    config = _config(tmp_path)
    off = VectorStates(tmp_path, config)
    assert off.status_for("image") == {"text": "unavailable", "image": "unavailable"}
    assert off.status_for("audio") == {"text": "unavailable", "image": "unavailable"}
    assert off.search_notes() == ["vector: unavailable", "visual: unavailable"]
    fake_states = VectorStates(tmp_path, config, provider=EncoderProvider(tmp_path, config, encoders=EncoderSet()))
    monkeypatch.setattr(fake_states, "text_available", lambda: True)
    monkeypatch.setattr(fake_states, "image_available", lambda: True)
    assert fake_states.status_for("image", has_text=True, has_image=True) == {"text": "ready", "image": "ready"}
    assert fake_states.status_for("image", text_failed=True, image_failed=True) == {"text": "failed", "image": "failed"}
    assert fake_states.status_for("video") == {"text": "pending", "image": "pending"}
    assert fake_states.status_for("audio", has_text=True) == {"text": "ready", "image": "unavailable"}
    assert fake_states.search_notes() == []
    partial = VectorStates(tmp_path, config, provider=EncoderProvider(tmp_path, config, encoders=EncoderSet()))
    monkeypatch.setattr(partial, "text_available", lambda: True)
    monkeypatch.setattr(partial, "image_available", lambda: False)
    assert partial.search_notes() == ["visual: unavailable"]


class _FakeEncoded:
    def __init__(self, ids: list[int], attention: list[int], types: list[int]) -> None:
        self.ids = ids
        self.attention_mask = attention
        self.type_ids = types


class _FakeTokenizer:
    def encode(self, text: str) -> _FakeEncoded:
        tokens = [101, *[200 + (ord(char) % 50) for char in text][:10], 102]
        return _FakeEncoded(tokens, [1] * len(tokens), [0] * len(tokens))


def test_tokenizer_wrapper_padding_truncation_and_specials(tmp_path: Path) -> None:
    path = tmp_path / "tokenizer.json"
    _write_tokenizer(path)
    wrapper = encoders.HFTokenizer(path, max_length=8, fixed_length=6)
    assert wrapper.pad_id == 0 and wrapper.cls_id == 101 and wrapper.sep_id == 102 and wrapper.unk_id == 100
    batch = wrapper.encode_batch(["ab", ""])
    assert batch.input_ids.shape == (2, 6)
    assert batch.attention_mask.shape == (2, 6)
    assert batch.type_ids.shape == (2, 6)
    assert int(batch.input_ids[1, 0]) == wrapper.pad_id
    assert int(batch.attention_mask[1, 0]) == 0
    empty = wrapper.encode_batch([])
    assert empty.input_ids.shape == (0, 0)
    ids, mask = wrapper.dummy_cls_sep()
    assert ids == [101, 102] and mask == [1, 1]
    variable = encoders.HFTokenizer(path, max_length=4)
    variable._tokenizer = _FakeTokenizer()
    out = variable.encode_batch(["abcdefghij", "a"])
    assert out.input_ids.shape == (2, 4)
    assert int(out.input_ids[1, 0]) == 101 and int(out.input_ids[1, 1]) == 247
    assert int(out.input_ids[1, 2]) == 102 and int(out.attention_mask[1, 3]) == 0
    raw = {"model": {"vocab": {}}, "added_tokens": [{"id": 50, "content": "<extra>", "special": True}]}
    assert encoders._find_token_id(raw, ("<extra>",), 7) == 50
    assert encoders._find_token_id({}, ("<missing>",), 7) == 7
    assert encoders._find_token_id({"model": {"vocab": {"x": 9}}}, ("x",), 7) == 9

    bad = tmp_path / "bad.json"
    bad.write_text("{bad", encoding="utf-8")
    with pytest.raises(CubbyError) as invalid_json:
        encoders.HFTokenizer(bad, max_length=8)
    assert invalid_json.value.code == "MODEL_UNAVAILABLE"
    bad.write_text("[]", encoding="utf-8")
    with pytest.raises(CubbyError):
        encoders.HFTokenizer(bad, max_length=8)


def test_onnx_runtime_loading_and_error_paths(tmp_path: Path, monkeypatch: Any) -> None:
    def missing(name: str) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(importlib, "import_module", missing)
    with pytest.raises(CubbyError) as no_runtime:
        encoders._load_onnx_runtime()
    assert no_runtime.value.code == "MODEL_UNAVAILABLE" and "onnxruntime" in no_runtime.value.message
    model_path = tmp_path / "model.onnx"
    model_path.write_bytes(b"x")
    with pytest.raises(CubbyError):
        encoders.create_onnx_session(model_path)

    class _Ort:
        class InferenceSession:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                raise ValueError("bad model")

    monkeypatch.setattr(importlib, "import_module", lambda name: _Ort())
    with pytest.raises(CubbyError) as bad_session:
        encoders.create_onnx_session(model_path)
    assert "ONNX 模型加载失败" in bad_session.value.message


def test_normalize_pool_and_extract_helpers() -> None:
    matrix = np.asarray([[3.0, 4.0], [0.0, 0.0]], dtype=np.float32)
    normalized = encoders._normalize_rows(matrix)
    assert np.allclose(normalized[0], [0.6, 0.8])
    assert np.allclose(normalized[1], [0.0, 0.0])
    assert encoders._normalize_rows(np.zeros((0, 3), dtype=np.float32)).shape == (0, 3)
    assert encoders._normalize_rows(np.asarray([3.0, 4.0], dtype=np.float32)).shape == (1, 2)
    hidden = np.asarray([[[1.0, 0.0], [3.0, 0.0]], [[5.0, 0.0], [7.0, 0.0]]], dtype=np.float32)
    attention = np.asarray([[1, 1], [1, 0]], dtype=np.int64)
    pooled = encoders._mean_pool(hidden, attention)
    assert np.allclose(pooled, [[2.0, 0.0], [5.0, 0.0]])
    extracted = encoders._extract_embedding(np.asarray([[[3.0, 4.0]]], dtype=np.float32), None)
    assert np.allclose(extracted, [[0.6, 0.8]])
    extracted3 = encoders._extract_embedding(hidden, attention)
    assert extracted3.shape == (2, 2)
    extracted2 = encoders._extract_embedding(np.asarray([[0.0, 2.0]], dtype=np.float32), None)
    assert np.allclose(extracted2, [[0.0, 1.0]])
    with pytest.raises(CubbyError):
        encoders._extract_embedding(np.asarray([1.0, 2.0], dtype=np.float32), None)


class _FakeSession:
    def __init__(self, inputs: list[str], outputs: list[str], result: np.ndarray) -> None:
        self._inputs = [_Named(item) for item in inputs]
        self._outputs = [_Named(item) for item in outputs]
        self._result = result
        self.feeds: list[dict[str, np.ndarray]] = []

    def get_inputs(self) -> list[_Named]:
        return self._inputs

    def get_outputs(self) -> list[_Named]:
        return self._outputs

    def run(self, output_names: list[str] | None, input_feed: Any) -> list[np.ndarray]:
        self.feeds.append(dict(input_feed))
        return [self._result]


class _Named:
    def __init__(self, name: str) -> None:
        self.name = name


def test_onnx_text_encoder_with_fake_session(tmp_path: Path, monkeypatch: Any) -> None:
    folder = tmp_path / "text_model"
    folder.mkdir()
    (folder / "model.onnx").write_bytes(b"x")
    _write_tokenizer(folder / "tokenizer.json")
    hidden = np.asarray([[[3.0, 4.0]]], dtype=np.float32)
    session = _FakeSession(["input_ids", "attention_mask", "token_type_ids"], ["last_hidden_state"], hidden)
    monkeypatch.setattr(encoders, "create_onnx_session", lambda path: session)
    encoder = encoders.OnnxTextEncoder(folder, model_name="text-model")
    assert encoder.model_name == "text-model"
    out = encoder.encode_texts(["a"])
    assert np.allclose(out[0], [0.6, 0.8])
    assert session.feeds and "input_ids" in session.feeds[0]
    assert "attention_mask" in session.feeds[0] and "token_type_ids" in session.feeds[0]
    assert encoder.encode_texts([]).shape == (0, 0)

    not_text_session = _FakeSession(["pixel_values"], ["last_hidden_state"], hidden)
    with pytest.raises(CubbyError):
        zeros = np.zeros((1, 1), dtype=np.int64)
        encoders._text_feed(not_text_session, encoders.TokenBatch(zeros, zeros, zeros))
    no_outputs = _FakeSession(["input_ids"], [], hidden)
    with pytest.raises(CubbyError):
        encoders._pick_output_name(no_outputs, ("x",))
    fallback = _FakeSession(["input_ids"], ["other"], hidden)
    assert encoders._pick_output_name(fallback, ("missing",)) == "other"


def _image_preprocessor() -> encoders.ImagePreprocessor:
    return encoders.ImagePreprocessor(
        {
            "size": {"width": 8, "height": 8},
            "image_mean": [0.5, 0.5, 0.5],
            "image_std": [0.5, 0.5, 0.5],
            "rescale_factor": 1.0 / 255.0,
            "do_resize": True,
            "do_center_crop": False,
        }
    )


def test_image_preprocessor_variants(tmp_path: Path) -> None:
    image = Image.new("RGB", (16, 16), (255, 255, 255))
    preprocess = _image_preprocessor()
    tensor = preprocess(image)
    assert tensor.shape == (3, 8, 8)
    assert np.allclose(tensor, (1.0 - 0.5) / 0.5)
    default_pre = encoders.ImagePreprocessor({})
    assert default_pre.width == 224 and default_pre.height == 224 and default_pre.rescale == 1.0 / 255.0
    cropped = encoders.ImagePreprocessor(
        {"size": {"width": 10, "height": 10}, "crop_size": {"width": 6, "height": 6}, "do_center_crop": True}
    )
    assert cropped(Image.new("RGB", (12, 12))).shape == (3, 6, 6)
    loaded = tmp_path / "image_model"
    loaded.mkdir()
    (loaded / "preprocessor_config.json").write_text("{}", encoding="utf-8")
    assert encoders.load_preprocessor(loaded).width == 224
    (loaded / "preprocessor_config.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(CubbyError):
        encoders.load_preprocessor(loaded)
    (loaded / "preprocessor_config.json").write_text("[]", encoding="utf-8")
    with pytest.raises(CubbyError):
        encoders.load_preprocessor(loaded)


def test_image_preprocessor_center_crop_geometry_and_shortest_edge() -> None:
    image = Image.new("RGB", (20, 10), (0, 0, 255))
    image.paste((255, 0, 0), (0, 0, 2, 10))
    image.paste((255, 0, 0), (18, 0, 20, 10))
    base = {
        "rescale_factor": 1.0,
        "image_mean": [0.0, 0.0, 0.0],
        "image_std": [1.0, 1.0, 1.0],
        "do_center_crop": True,
    }
    cropped = encoders.ImagePreprocessor(
        {**base, "size": {"width": 10, "height": 10}, "crop_size": {"width": 6, "height": 6}}
    )
    tensor = cropped(image)
    assert tensor.shape == (3, 6, 6)
    assert np.allclose(tensor[0], 0.0)
    wide = encoders.ImagePreprocessor({**base, "size": {"shortest_edge": 10}, "do_center_crop": False})
    assert wide(Image.new("RGB", (20, 10), (255, 255, 255))).shape == (3, 10, 20)
    short_crop = encoders.ImagePreprocessor(
        {**base, "size": {"shortest_edge": 10}, "crop_size": {"width": 6, "height": 6}}
    )
    assert short_crop(image).shape == (3, 6, 6)


def _setup_image_folder(folder: Path, *, combined: bool) -> None:
    folder.mkdir(parents=True)
    if combined:
        (folder / "model_quantized.onnx").write_bytes(b"x")
    else:
        (folder / "vision_model.onnx").write_bytes(b"x")
        (folder / "text_model.onnx").write_bytes(b"x")
    _write_tokenizer(folder / "tokenizer.json")
    (folder / "preprocessor_config.json").write_text(json.dumps({"size": {"width": 8, "height": 8}}), encoding="utf-8")


def test_onnx_image_encoder_combined_and_split(tmp_path: Path, monkeypatch: Any) -> None:
    combined_folder = tmp_path / "combined"
    _setup_image_folder(combined_folder, combined=True)
    combined_session = _FakeSession(
        ["input_ids", "pixel_values", "attention_mask"],
        ["text_embeds", "image_embeds"],
        np.asarray([[3.0, 4.0]], dtype=np.float32),
    )
    monkeypatch.setattr(encoders, "create_onnx_session", lambda path: combined_session)
    combined = encoders.OnnxImageEncoder(combined_folder, model_name="clip")
    text_out = combined.encode_texts(["红色"])
    assert np.allclose(text_out[0], [0.6, 0.8])
    assert "input_ids" in combined_session.feeds[-1] and "pixel_values" in combined_session.feeds[-1]
    image_out = combined.encode_images([Image.new("RGB", (16, 16), (255, 0, 0))])
    assert np.allclose(image_out[0], [0.6, 0.8])
    assert "input_ids" in combined_session.feeds[-1] and "pixel_values" in combined_session.feeds[-1]
    assert combined.encode_texts([]).shape == (0, 0)
    assert combined.encode_images([]).shape == (0, 0)

    split_folder = tmp_path / "split"
    _setup_image_folder(split_folder, combined=False)
    text_session = _FakeSession(
        ["input_ids", "attention_mask"], ["text_embeds"], np.asarray([[0.0, 2.0]], dtype=np.float32)
    )
    vision_session = _FakeSession(["pixel_values"], ["image_embeds"], np.asarray([[2.0, 0.0]], dtype=np.float32))

    def choose(path: Path) -> Any:
        return text_session if path.name == "text_model.onnx" else vision_session

    monkeypatch.setattr(encoders, "create_onnx_session", choose)
    split = encoders.OnnxImageEncoder(split_folder, model_name="clip-split")
    assert np.allclose(split.encode_texts(["a"])[0], [0.0, 1.0])
    assert np.allclose(split.encode_images([Image.new("RGB", (10, 10))])[0], [1.0, 0.0])
    assert "pixel_values" in vision_session.feeds[0]
    assert "input_ids" not in vision_session.feeds[0]

    bad_vision = _FakeSession(["other_input"], ["image_embeds"], np.asarray([[2.0, 0.0]], dtype=np.float32))
    monkeypatch.setattr(
        encoders, "create_onnx_session", lambda path: bad_vision if path.name == "vision_model.onnx" else text_session
    )
    broken = encoders.OnnxImageEncoder(split_folder, model_name="clip-split")
    with pytest.raises(CubbyError):
        broken.encode_images([Image.new("RGB", (10, 10))])
    monkeypatch.setattr(
        encoders,
        "create_onnx_session",
        lambda path: (_ for _ in ()).throw(CubbyError("MODEL_UNAVAILABLE", "视觉加载失败")),
    )
    with pytest.raises(CubbyError):
        encoders.OnnxImageEncoder(split_folder, model_name="clip-split")
