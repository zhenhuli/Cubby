from __future__ import annotations

import pytest

from cubby_library.errors import CubbyError
from cubby_library.storage.object_keys import validate_object_for_mime

IMAGE_KEY = "images/2026/01/abcdef012345.png"
PREVIEW_KEY = "previews/2026/01/abcdef012345.jpg"
PROXY_KEY = "proxies/2026/01/abcdef012345.mp4"


def test_validate_object_for_mime_accepts_matching_combinations() -> None:
    assert validate_object_for_mime("asset", IMAGE_KEY, " IMAGE/PNG ") == "image/png"
    assert validate_object_for_mime("asset", "videos/2026/01/abcdef012345.webm", "video/webm") == "video/webm"
    assert validate_object_for_mime("asset", "audios/2026/01/abcdef012345.m4a", "audio/mp4") == "audio/mp4"
    assert validate_object_for_mime("preview", PREVIEW_KEY, "image/jpeg") == "image/jpeg"
    assert validate_object_for_mime("proxy", PROXY_KEY, "video/mp4") == "video/mp4"


def test_validate_object_for_mime_rejects_mismatches() -> None:
    cases = [
        ("asset", IMAGE_KEY, "image/jpeg", "UNSUPPORTED_MEDIA"),
        ("asset", IMAGE_KEY, "text/plain", "UNSUPPORTED_MEDIA"),
        ("preview", PREVIEW_KEY, "video/mp4", "UNSUPPORTED_MEDIA"),
        ("proxy", PROXY_KEY, "image/png", "UNSUPPORTED_MEDIA"),
        ("asset", PREVIEW_KEY, "image/png", "INVALID_ARGUMENT"),
        ("preview", IMAGE_KEY, "image/png", "INVALID_ARGUMENT"),
        ("proxy", IMAGE_KEY, "video/mp4", "INVALID_ARGUMENT"),
        ("asset", "../escape.png", "image/png", "INVALID_ARGUMENT"),
        ("bad", IMAGE_KEY, "image/png", "INVALID_ARGUMENT"),
        ("asset", IMAGE_KEY, "image/gif", "UNSUPPORTED_MEDIA"),
    ]
    for purpose, key, mime, code in cases:
        with pytest.raises(CubbyError) as excinfo:
            validate_object_for_mime(purpose, key, mime)
        assert excinfo.value.code == code
