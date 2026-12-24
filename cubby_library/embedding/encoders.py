"""ONNX 文本/图像编码器与分词、预处理工具（docs/05 §1、§4）。"""

from __future__ import annotations

import importlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from cubby_library.errors import CubbyError

FloatArray = NDArray[np.float32]
IntArray = NDArray[np.int64]

TEXT_MAX_TOKENS = 512
IMAGE_TEXT_MAX_TOKENS = 52
DEFAULT_IMAGE_MEAN = (0.48145466, 0.4578275, 0.40821073)
DEFAULT_IMAGE_STD = (0.26862954, 0.26130258, 0.27577711)


class TextEncoder(Protocol):
    """文本向量编码器协议（真实 ONNX 与测试假编码器共用）。"""

    model_name: str

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        """返回 L2 归一化的 float32 矩阵（n, dim）。"""


class ImageEncoder(Protocol):
    """图像向量编码器协议：文本塔编码查询，视觉塔编码图片/视频封面。"""

    model_name: str

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        """用图像模型文本塔编码查询文本，返回 L2 归一化矩阵。"""

    def encode_images(self, images: Sequence[Image.Image]) -> FloatArray:
        """用视觉塔编码 PIL 图片，返回 L2 归一化矩阵。"""


def encode_queries(encoder: TextEncoder | ImageEncoder, texts: Sequence[str]) -> FloatArray:
    """批量查询编码：统一套用模型卡 query_prefix 后一次 encode_texts，保证主查询与变体同批编码。"""
    items = [str(text) for text in texts]
    if not items:
        return np.zeros((0, 0), dtype=np.float32)
    prefix = str(getattr(encoder, "query_prefix", ""))
    return encoder.encode_texts([prefix + text for text in items])


def encode_query(encoder: TextEncoder | ImageEncoder, text: str) -> FloatArray:
    """查询编码：套用模型卡的 query_prefix 后调用编码器（注入的假编码器无该属性视为空串）。"""
    return encode_queries(encoder, [text])


def encode_passage(encoder: TextEncoder, text: str) -> FloatArray:
    """文档（素材拼装文本）编码：套用模型卡的 passage_prefix 后调用编码器。"""
    prefix = str(getattr(encoder, "passage_prefix", ""))
    return encoder.encode_texts([prefix + text])


def encoder_hash_key(encoder: TextEncoder | ImageEncoder) -> str:
    """向量哈希使用的模型指纹键；编码器未提供 hash_key 时退回模型名。"""
    key = getattr(encoder, "hash_key", None)
    return key if isinstance(key, str) and key else encoder.model_name


class _EncodedLike(Protocol):
    ids: list[int]
    attention_mask: list[int]
    type_ids: list[int]


class _TokenizerLike(Protocol):
    def encode(self, text: str) -> _EncodedLike: ...


class _NodeArgLike(Protocol):
    name: str


class _SessionLike(Protocol):
    def get_inputs(self) -> list[_NodeArgLike]: ...

    def get_outputs(self) -> list[_NodeArgLike]: ...

    def run(
        self,
        output_names: list[str] | None,
        input_feed: Mapping[str, NDArray[np.generic]],
    ) -> list[NDArray[np.generic]]: ...


@dataclass(frozen=True)
class TokenBatch:
    input_ids: IntArray
    attention_mask: IntArray
    type_ids: IntArray


def _load_onnx_runtime() -> Any:
    try:
        return importlib.import_module("onnxruntime")
    except ImportError as exc:
        raise CubbyError(
            "MODEL_UNAVAILABLE",
            "缺少向量运行时依赖 onnxruntime",
            hint="运行 pip install onnxruntime（或重新安装项目依赖）后重启服务",
        ) from exc


def create_onnx_session(path: Path) -> _SessionLike:
    """加载 ONNX 会话；依赖缺失或模型损坏统一抛 MODEL_UNAVAILABLE。"""
    ort = _load_onnx_runtime()
    try:
        session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    except Exception as exc:
        raise CubbyError(
            "MODEL_UNAVAILABLE",
            f"ONNX 模型加载失败：{path.name}",
            hint="重新拉取模型或检查模型文件完整性",
        ) from exc
    return cast(_SessionLike, session)


class _SpecialIds(Protocol):
    pad_id: int
    cls_id: int
    sep_id: int


def _read_tokenizer_json(path: Path) -> Mapping[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CubbyError("MODEL_UNAVAILABLE", "tokenizer.json 无法读取或不是合法 JSON") from exc
    if not isinstance(raw, dict):
        raise CubbyError("MODEL_UNAVAILABLE", "tokenizer.json 顶层必须是对象")
    return raw


def _find_token_id(raw: Mapping[str, Any], candidates: Sequence[str], default: int) -> int:
    vocab: Any = raw.get("model", {}).get("vocab", {}) if isinstance(raw.get("model"), dict) else {}
    if isinstance(vocab, dict):
        for token in candidates:
            if token in vocab and isinstance(vocab[token], int):
                return int(vocab[token])
    added = raw.get("added_tokens", [])
    if isinstance(added, list):
        for item in added:
            if isinstance(item, dict) and item.get("content") in candidates and isinstance(item.get("id"), int):
                return int(item["id"])
    return default


def _load_tokenizer(path: Path, max_length: int) -> _TokenizerLike:
    try:
        from tokenizers import Tokenizer
    except ImportError as exc:
        raise CubbyError(
            "MODEL_UNAVAILABLE",
            "缺少向量运行时依赖 tokenizers",
            hint="运行 pip install tokenizers（或重新安装项目依赖）后重启服务",
        ) from exc
    try:
        editable: Any = Tokenizer.from_file(str(path))
        if hasattr(editable, "enable_truncation"):
            editable.enable_truncation(max_length=max_length)
            runtime: Any = editable
        else:
            from tokenizers import Truncation

            editable.truncation = Truncation(max_length=max_length)
            runtime = editable.compile()
    except Exception as exc:
        raise CubbyError("MODEL_UNAVAILABLE", "tokenizer.json 加载失败") from exc
    return cast(_TokenizerLike, runtime)


class HFTokenizer:
    """包装 tokenizers.Tokenizer，负责截断、补齐与特殊 token id。"""

    def __init__(self, path: Path, *, max_length: int, fixed_length: int | None = None) -> None:
        raw = _read_tokenizer_json(path)
        self.pad_id = _find_token_id(raw, ("[PAD]", "<pad>", "<|endoftext|>"), 0)
        self.unk_id = _find_token_id(raw, ("[UNK]", "<unk>"), 100)
        self.cls_id = _find_token_id(raw, ("[CLS]", "<s>", "<|startoftext|>"), 101)
        self.sep_id = _find_token_id(raw, ("[SEP]", "</s>", "<|endoftext|>"), 102)
        self._fixed_length = fixed_length
        self._max_length = max_length
        self._tokenizer = _load_tokenizer(path, max_length)

    def _encode_raw(self, texts: Sequence[str]) -> list[tuple[list[int], list[int], list[int]]]:
        result: list[tuple[list[int], list[int], list[int]]] = []
        for text in texts:
            encoded = self._tokenizer.encode(text)
            ids = [int(item) for item in encoded.ids][: self._max_length]
            mask = [int(item) for item in encoded.attention_mask][: len(ids)]
            types = ([int(item) for item in encoded.type_ids] + [0] * len(ids))[: len(ids)]
            result.append((ids, mask, types))
        return result

    def encode_batch(self, texts: Sequence[str]) -> TokenBatch:
        encoded = self._encode_raw(texts)
        if not encoded:
            empty = np.zeros((0, 0), dtype=np.int64)
            return TokenBatch(empty, empty.copy(), empty.copy())
        longest = max(len(ids) for ids, _, _ in encoded) or 1
        width = self._fixed_length if self._fixed_length is not None else min(longest, self._max_length)
        width = max(1, width)
        count = len(encoded)
        input_ids = np.full((count, width), self.pad_id, dtype=np.int64)
        attention = np.zeros((count, width), dtype=np.int64)
        types = np.zeros((count, width), dtype=np.int64)
        for row, (ids, mask, type_ids) in enumerate(encoded):
            limit = min(len(ids), width)
            input_ids[row, :limit] = ids[:limit]
            attention[row, :limit] = mask[:limit]
            types[row, :limit] = type_ids[:limit]
        return TokenBatch(input_ids, attention, types)

    def dummy_cls_sep(self) -> tuple[list[int], list[int]]:
        ids = [self.cls_id, self.sep_id][: self._max_length]
        return ids, [1] * len(ids)


def _normalize_rows(matrix: FloatArray) -> FloatArray:
    array = np.asarray(matrix, dtype=np.float32)
    if array.ndim == 1:
        array = array.reshape(1, -1)
    if array.size == 0:
        return array.astype(np.float32, copy=False)
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    safe = np.maximum(norms, np.float32(1e-12))
    return cast(FloatArray, (array / safe).astype(np.float32, copy=False))


def _mean_pool(hidden: FloatArray, attention: IntArray) -> FloatArray:
    mask = attention.astype(np.float32)[..., None]
    summed = (hidden * mask).sum(axis=1)
    counts = np.maximum(mask.sum(axis=1), np.float32(1e-9))
    return cast(FloatArray, (summed / counts).astype(np.float32, copy=False))


def _extract_embedding(output: NDArray[np.generic], attention: IntArray | None, *, pooling: str = "mean") -> FloatArray:
    """从模型输出取向量：3D 输出按 pooling（mean/cls）池化，2D 输出视为已池化。"""
    array = np.asarray(output, dtype=np.float32)
    if array.ndim == 3:
        if pooling == "cls":
            return _normalize_rows(cast(FloatArray, array[:, 0, :]))
        pooled: FloatArray
        if attention is None:
            pooled = np.asarray(array.mean(axis=1), dtype=np.float32)
        else:
            mask_attention = attention[: array.shape[0], : array.shape[1]]
            pooled = _mean_pool(cast(FloatArray, array), mask_attention.astype(np.int64))
        return _normalize_rows(pooled)
    if array.ndim == 2:
        return _normalize_rows(cast(FloatArray, array))
    raise CubbyError("MODEL_UNAVAILABLE", "模型输出张量形状不受支持")


def _pick_output_name(session: _SessionLike, preferred: Sequence[str]) -> str:
    names = [item.name for item in session.get_outputs()]
    if not names:
        raise CubbyError("MODEL_UNAVAILABLE", "ONNX 模型没有输出")
    for token in preferred:
        for name in names:
            if token in name.lower():
                return name
    return names[0]


def _text_feed(
    session: _SessionLike,
    batch: TokenBatch,
) -> dict[str, NDArray[np.generic]]:
    names = {item.name for item in session.get_inputs()}
    feed: dict[str, NDArray[np.generic]] = {}
    if "input_ids" in names:
        feed["input_ids"] = batch.input_ids
    if "attention_mask" in names:
        feed["attention_mask"] = batch.attention_mask
    if "token_type_ids" in names:
        feed["token_type_ids"] = batch.type_ids
    if "input_ids" not in feed:
        raise CubbyError("MODEL_UNAVAILABLE", "文本模型缺少 input_ids 输入")
    return feed


class OnnxTextEncoder:
    """arch=bert-mean 文本编码器族：WordPiece 分词 + 池化（mean/cls）+ L2 归一化。"""

    def __init__(
        self,
        folder: Path,
        *,
        model_name: str,
        max_tokens: int = TEXT_MAX_TOKENS,
        pooling: str = "mean",
        query_prefix: str = "",
        passage_prefix: str = "",
        hash_key: str | None = None,
    ) -> None:
        if pooling not in ("mean", "cls"):
            raise CubbyError("MODEL_UNAVAILABLE", f"不支持的文本池化方式：{pooling}", hint="pooling 只能是 mean 或 cls")
        self.model_name = model_name
        self.hash_key = hash_key or model_name
        self.query_prefix = query_prefix
        self.passage_prefix = passage_prefix
        self.pooling = pooling
        self._tokenizer = HFTokenizer(folder / "tokenizer.json", max_length=max_tokens)
        self._session = create_onnx_session(folder / "model.onnx")
        self._output_name = _pick_output_name(self._session, ("last_hidden_state", "sentence_embedding"))

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        batch = self._tokenizer.encode_batch(texts)
        feed = _text_feed(self._session, batch)
        outputs = self._session.run([self._output_name], feed)
        return _extract_embedding(outputs[0], batch.attention_mask, pooling=self.pooling)


def _config_floats(raw: Mapping[str, Any], key: str, default: Sequence[float]) -> tuple[float, float, float]:
    value = raw.get(key)
    if isinstance(value, list) and len(value) == 3 and all(isinstance(item, (int, float)) for item in value):
        return float(value[0]), float(value[1]), float(value[2])
    return float(default[0]), float(default[1]), float(default[2])


def _shortest_edge(raw: Mapping[str, Any]) -> int | None:
    size = raw.get("size")
    if isinstance(size, Mapping) and "shortest_edge" in size:
        return max(1, int(size["shortest_edge"]))
    return None


def _target_size(raw: Mapping[str, Any]) -> tuple[int, int]:
    size = raw.get("size") if isinstance(raw.get("size"), Mapping) else raw.get("crop_size")
    if isinstance(size, Mapping) and "width" in size and "height" in size:
        return int(size["width"]), int(size["height"])
    crop = raw.get("crop_size")
    if isinstance(crop, Mapping) and "width" in crop and "height" in crop:
        return int(crop["width"]), int(crop["height"])
    edge = _shortest_edge(raw)
    if edge is not None:
        return edge, edge
    return 224, 224


def _resize_shortest_edge(image: Image.Image, edge: int) -> Image.Image:
    width, height = image.size
    if width <= height:
        return image.resize((edge, max(1, int(height * edge / width))), Image.Resampling.BICUBIC)
    return image.resize((max(1, int(width * edge / height)), edge), Image.Resampling.BICUBIC)


def _center_crop(image: Image.Image, width: int, height: int) -> Image.Image:
    left = (image.width - width) // 2
    top = (image.height - height) // 2
    return image.crop((left, top, left + width, top + height))


class ImagePreprocessor:
    """Chinese-CLIP 图片预处理：RGB、缩放、缩放系数与逐通道归一化。"""

    def __init__(self, config: Mapping[str, Any]) -> None:
        self.width, self.height = _target_size(config)
        self.shortest_edge = _shortest_edge(config)
        self.mean = _config_floats(config, "image_mean", DEFAULT_IMAGE_MEAN)
        self.std = _config_floats(config, "image_std", DEFAULT_IMAGE_STD)
        raw_rescale = config.get("rescale_factor")
        self.rescale = float(raw_rescale) if isinstance(raw_rescale, (int, float)) else 1.0 / 255.0
        self.do_resize = bool(config.get("do_resize", True))
        self.do_center_crop = bool(config.get("do_center_crop", False))
        crop = config.get("crop_size")
        if isinstance(crop, Mapping) and "width" in crop and "height" in crop:
            self.crop_width, self.crop_height = int(crop["width"]), int(crop["height"])
        else:
            self.crop_width, self.crop_height = self.width, self.height

    def __call__(self, image: Image.Image) -> FloatArray:
        rgb = image.convert("RGB")
        if self.do_resize and self.shortest_edge is not None:
            rgb = _resize_shortest_edge(rgb, self.shortest_edge)
        elif self.do_resize:
            rgb = rgb.resize((self.width, self.height), Image.Resampling.BICUBIC)
        if self.do_center_crop:
            rgb = _center_crop(rgb, self.crop_width, self.crop_height)
        array = (np.asarray(rgb, dtype=np.float32) * np.float32(self.rescale)).astype(np.float32, copy=False)
        mean = np.asarray(self.mean, dtype=np.float32)
        std = np.asarray(self.std, dtype=np.float32)
        normalized: FloatArray = ((array - mean) / std).astype(np.float32, copy=False)
        return cast(FloatArray, normalized.transpose(2, 0, 1).astype(np.float32, copy=False))


def load_preprocessor(folder: Path) -> ImagePreprocessor:
    path = folder / "preprocessor_config.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CubbyError("MODEL_UNAVAILABLE", "preprocessor_config.json 无法读取或不是合法 JSON") from exc
    if not isinstance(raw, dict):
        raise CubbyError("MODEL_UNAVAILABLE", "preprocessor_config.json 顶层必须是对象")
    return ImagePreprocessor(raw)


def _dummy_text_batch(tokenizer: HFTokenizer) -> TokenBatch:
    ids, mask = tokenizer.dummy_cls_sep()
    return TokenBatch(
        np.asarray([ids], dtype=np.int64),
        np.asarray([mask], dtype=np.int64),
        np.zeros((1, len(ids)), dtype=np.int64),
    )


class _ClipSessions:
    """组合图或分体图的会话持有者：统一文本塔与视觉塔执行。"""

    def __init__(self, folder: Path) -> None:
        combined = folder / "model_quantized.onnx"
        self.combined = combined.is_file()
        if self.combined:
            self.text_session = create_onnx_session(combined)
            self.image_session = self.text_session
        else:
            self.text_session = create_onnx_session(folder / "text_model.onnx")
            self.image_session = create_onnx_session(folder / "vision_model.onnx")
        self.text_output = _pick_output_name(
            self.text_session, ("text_embeds", "text_features", "embeds") if self.combined else ("text_embeds",)
        )
        self.image_output = _pick_output_name(
            self.image_session,
            ("image_embeds", "image_features", "embeds") if self.combined else ("image_embeds",),
        )


class OnnxImageEncoder:
    """arch=clip 图像编码器族：文本塔编码查询、视觉塔编码图片。"""

    def __init__(
        self,
        folder: Path,
        *,
        model_name: str,
        max_tokens: int = IMAGE_TEXT_MAX_TOKENS,
        query_prefix: str = "",
        hash_key: str | None = None,
    ) -> None:
        self.model_name = model_name
        self.hash_key = hash_key or model_name
        self.query_prefix = query_prefix
        self.passage_prefix = ""
        self._tokenizer = HFTokenizer(folder / "tokenizer.json", max_length=max_tokens, fixed_length=max_tokens)
        self._preprocess = load_preprocessor(folder)
        self._sessions = _ClipSessions(folder)

    def _dummy_pixels(self) -> FloatArray:
        return np.zeros((1, 3, self._preprocess.height, self._preprocess.width), dtype=np.float32)

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        batch = self._tokenizer.encode_batch(texts)
        feed = _text_feed(self._sessions.text_session, batch)
        if self._sessions.combined:
            input_names = {item.name for item in self._sessions.text_session.get_inputs()}
            if "pixel_values" in input_names:
                feed["pixel_values"] = self._dummy_pixels()
        outputs = self._sessions.text_session.run([self._sessions.text_output], feed)
        return _extract_embedding(outputs[0], batch.attention_mask)

    def encode_images(self, images: Sequence[Image.Image]) -> FloatArray:
        if not images:
            return np.zeros((0, 0), dtype=np.float32)
        pixels = np.stack([self._preprocess(image) for image in images], axis=0).astype(np.float32)
        feed: dict[str, NDArray[np.generic]] = {}
        input_names = {item.name for item in self._sessions.image_session.get_inputs()}
        if self._sessions.combined:
            dummy = _dummy_text_batch(self._tokenizer)
            text_feed = _text_feed(self._sessions.image_session, dummy)
            feed.update(text_feed)
        for name in ("pixel_values", "image", "images"):
            if name in input_names:
                feed[name] = pixels
                break
        else:
            raise CubbyError("MODEL_UNAVAILABLE", "视觉模型缺少图片输入")
        outputs = self._sessions.image_session.run([self._sessions.image_output], feed)
        return _extract_embedding(outputs[0], None)
