"""测试用确定性假编码器：无需 ONNX 权重即可验证语义路与 worker（docs/07）。"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from cubby_library.embedding.compose import compose_text
from cubby_library.embedding.provider import EncoderSet
from cubby_library.storage.assets import AssetRow

FloatArray = NDArray[np.float32]
VECTOR_DIM = 16

SEMANTIC_GROUPS: tuple[tuple[str, ...], ...] = (
    ("橘猫", "猫咪", "喵星人", "窗台橘猫", "猫"),
    ("海边", "日落", "晚霞", "海岸", "大海", "沙滩", "海浪"),
    ("背景音乐", "吉他", "钢琴", "旋律", "音乐"),
    ("雨声", "雨滴", "雷雨", "下雨", "雨"),
)
COLOR_GROUPS: tuple[tuple[str, ...], ...] = (
    ("红色", "红"),
    ("绿色", "绿"),
    ("蓝色", "蓝"),
    ("黄色", "黄"),
)
FALLBACK_START = 10


def _normalize(vector: NDArray[np.float64]) -> FloatArray:
    norm = float(np.linalg.norm(vector))
    if norm <= 1e-12:
        vector = np.zeros_like(vector)
        vector[FALLBACK_START] = 1.0
        norm = 1.0
    return (vector / norm).astype(np.float32)


def shared_text_vector(text: str) -> FloatArray:
    """按语义词组/颜色词映射到低维正交空间；未知文本用稳定哈希投影。"""
    lower = text.lower()
    vector = np.zeros(VECTOR_DIM, dtype=np.float64)
    matched = False
    for index, terms in enumerate(SEMANTIC_GROUPS):
        hits = sum(1 for term in terms if term in lower)
        if hits:
            vector[index] = 1.0 + 0.1 * min(hits, 3)
            matched = True
    for offset, terms in enumerate(COLOR_GROUPS):
        hits = sum(1 for term in terms if term in lower)
        if hits:
            vector[6 + offset] = 1.0 + 0.1 * min(hits, 3)
            matched = True
    if not matched:
        digest = hashlib.sha256(lower.encode("utf-8")).digest()
        span = VECTOR_DIM - FALLBACK_START
        for index in range(span):
            vector[FALLBACK_START + index] = digest[index] / 255.0 - 0.5
    return _normalize(vector)


class FakeTextEncoder:
    def __init__(self, model_name: str = "bge-small-zh-v1.5") -> None:
        self.model_name = model_name

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        if not texts:
            return np.zeros((0, VECTOR_DIM), dtype=np.float32)
        return np.stack([shared_text_vector(text) for text in texts], axis=0).astype(np.float32)


class FakeImageEncoder:
    def __init__(self, model_name: str = "chinese-clip-vit-b16") -> None:
        self.model_name = model_name

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        if not texts:
            return np.zeros((0, VECTOR_DIM), dtype=np.float32)
        return np.stack([shared_text_vector(text) for text in texts], axis=0).astype(np.float32)

    def encode_images(self, images: Sequence[Image.Image]) -> FloatArray:
        if not images:
            return np.zeros((0, VECTOR_DIM), dtype=np.float32)
        rows: list[FloatArray] = []
        for image in images:
            small = image.convert("RGB").resize((8, 8))
            pixels = np.asarray(small, dtype=np.float64).reshape(-1, 3)
            mean = pixels.mean(axis=0)
            vector = np.zeros(VECTOR_DIM, dtype=np.float64)
            red, green, blue = float(mean[0]), float(mean[1]), float(mean[2])
            if red >= green and red >= blue:
                vector[6] = 1.0
            elif green >= red and green >= blue:
                vector[7] = 1.0
            else:
                vector[8] = 1.0
            rows.append(_normalize(vector))
        return np.stack(rows, axis=0).astype(np.float32)


def fake_encoder_set() -> EncoderSet:
    return EncoderSet(text=FakeTextEncoder(), image=FakeImageEncoder())


def composed_text_for(row: AssetRow, tags: Sequence[str]) -> str:
    """测试辅助：与 worker 完全一致的拼装文本。"""
    return compose_text(
        {
            "media_type": row.media_type,
            "category": row.category,
            "caption": row.caption,
            "description": row.description,
            "extra_keywords": row.extra_keywords,
            "attributes": row.attributes,
            "transcript": row.transcript,
        },
        tags,
    )
