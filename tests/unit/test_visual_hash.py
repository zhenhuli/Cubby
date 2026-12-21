from __future__ import annotations

import pytest
from PIL import Image, ImageEnhance

from cubby_library.visual_hash import (
    HASH_BITS,
    NEAR_DUPLICATE_MAX_DISTANCE,
    VISUAL_HASH_ALGORITHM,
    compute_visual_hash,
    hamming_distance,
    similarity_score,
)
from tests.helpers import image_to_bytes, patterned_image


def encode(image: Image.Image, fmt: str = "PNG", **kwargs: object) -> bytes:
    return image_to_bytes(image, fmt, **kwargs)


def test_visual_hash_variants_share_hash_and_distinct_scene_differs() -> None:
    base = patterned_image(1)
    original = encode(base)
    hash_value = compute_visual_hash(original)
    assert hash_value is not None and len(hash_value) == 16
    assert VISUAL_HASH_ALGORITHM == "phash-dct-63"
    variants = [
        encode(base.resize((100, 75))),
        encode(base, "JPEG", quality=60),
        encode(ImageEnhance.Brightness(base).enhance(1.2), "JPEG", quality=80),
        encode(base.crop((10, 8, 190, 142)), "JPEG", quality=80),
    ]
    for variant in variants:
        variant_hash = compute_visual_hash(variant)
        assert variant_hash is not None
        assert hamming_distance(hash_value, variant_hash) <= NEAR_DUPLICATE_MAX_DISTANCE
    distinct = compute_visual_hash(encode(patterned_image(2)))
    assert distinct is not None
    assert hamming_distance(hash_value, distinct) > NEAR_DUPLICATE_MAX_DISTANCE


def test_visual_hash_handles_alpha_and_low_detail_or_invalid() -> None:
    solid = encode(Image.new("RGBA", (40, 30), (120, 80, 200, 120)))
    assert compute_visual_hash(solid) is None
    assert compute_visual_hash(b"not an image") is None
    alpha_scene = patterned_image(3).convert("RGBA")
    alpha_scene.putalpha(180)
    alpha_hash = compute_visual_hash(encode(alpha_scene))
    rgb_hash = compute_visual_hash(encode(patterned_image(3).convert("RGB")))
    assert alpha_hash is not None and rgb_hash is not None
    assert hamming_distance(alpha_hash, rgb_hash) <= NEAR_DUPLICATE_MAX_DISTANCE
    tiny = encode(Image.new("RGB", (1, 1), (10, 20, 30)))
    assert compute_visual_hash(tiny) is None


def test_hamming_distance_and_similarity_validation() -> None:
    assert hamming_distance("0" * 16, "0" * 16) == 0
    assert hamming_distance("0" * 16, "0" * 15 + "1") == 1
    assert similarity_score(0) == 1.0
    assert similarity_score(HASH_BITS) == 0.0
    assert similarity_score(NEAR_DUPLICATE_MAX_DISTANCE) == round(1.0 - NEAR_DUPLICATE_MAX_DISTANCE / HASH_BITS, 4)
    with pytest.raises(ValueError):
        hamming_distance("zz", "0" * 16)
    with pytest.raises(ValueError):
        hamming_distance("-1", "0" * 16)
    with pytest.raises(ValueError):
        hamming_distance("f" * 16, "0" * 16)
    with pytest.raises(ValueError):
        similarity_score(-1)
    with pytest.raises(ValueError):
        similarity_score(HASH_BITS + 1)
