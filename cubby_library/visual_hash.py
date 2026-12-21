"""图片感知哈希：64 位分布式 DCT 哈希（63 位有效位）与汉明距离（docs/03 §2.4）。"""

from __future__ import annotations

import io
import math

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageOps, ImageStat, UnidentifiedImageError

VISUAL_HASH_ALGORITHM = "phash-dct-63"
HASH_BITS = 63
NEAR_DUPLICATE_MAX_DISTANCE = 12
_MIN_STDDEV = 4.0
_CENTER_CROP = 0.08
_SAMPLE_SIZE = 32
_LOW_FREQ = 8


def _dct_matrix() -> NDArray[np.float64]:
    size = _SAMPLE_SIZE
    matrix = np.zeros((size, size), dtype=np.float64)
    for k in range(size):
        scale = math.sqrt(1.0 / size) if k == 0 else math.sqrt(2.0 / size)
        for n in range(size):
            matrix[k, n] = scale * math.cos(math.pi * (n + 0.5) * k / size)
    return matrix


_DCT = _dct_matrix()


def _to_grayscale(image: Image.Image) -> Image.Image:
    if "A" in image.getbands():
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, rgba).convert("RGB")
    else:
        image = image.convert("RGB")
    return image.convert("L")


def compute_visual_hash(data: bytes) -> str | None:
    """计算图片的感知哈希；纯色/低细节图片或无法解码时返回 None。"""
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format == "JPEG":
                image.draft("RGB", (96, 96))
            image.load()
            oriented = ImageOps.exif_transpose(image)
            gray = _to_grayscale(oriented)
            width, height = gray.size
            margin_x, margin_y = int(width * _CENTER_CROP), int(height * _CENTER_CROP)
            if margin_x or margin_y:
                gray = gray.crop((margin_x, margin_y, width - margin_x, height - margin_y))
            grayscale = gray.resize((_SAMPLE_SIZE, _SAMPLE_SIZE), Image.Resampling.LANCZOS)
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    if float(ImageStat.Stat(grayscale).stddev[0]) < _MIN_STDDEV:
        return None
    pixels = np.asarray(grayscale, dtype=np.float64)
    coefficients = (_DCT @ pixels @ _DCT.T)[:_LOW_FREQ, :_LOW_FREQ].flatten()[1:]
    median = float(np.median(coefficients))
    value = 0
    for bit in coefficients > median:
        value = (value << 1) | (1 if bool(bit) else 0)
    return f"{value:016x}"


def _hash_int(value: str) -> int:
    try:
        parsed = int(value, 16)
    except (TypeError, ValueError) as exc:
        raise ValueError("感知哈希必须是十六进制字符串") from exc
    if parsed < 0 or parsed >= 1 << HASH_BITS:
        raise ValueError("感知哈希超出 63 位范围")
    return parsed


def hamming_distance(left: str, right: str) -> int:
    """计算两个感知哈希的汉明距离（0–63）。"""
    return (_hash_int(left) ^ _hash_int(right)).bit_count()


def similarity_score(distance: int) -> float:
    """把汉明距离换算为 0–1 的相似度，保留 4 位小数。"""
    if distance < 0 or distance > HASH_BITS:
        raise ValueError("汉明距离超出范围")
    return round(1.0 - distance / HASH_BITS, 4)
