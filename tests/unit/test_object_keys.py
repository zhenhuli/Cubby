from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cubby_library.errors import CubbyError
from cubby_library.storage.object_keys import (
    ASSET_KEY_RE,
    OBJECT_KEY_RE,
    PREVIEW_KEY_RE,
    PROXY_KEY_RE,
    extension_for_mime,
    generate_object_key,
    media_type_for_mime,
    object_path,
    validate_asset_key,
    validate_mime_for_purpose,
    validate_object_key,
    validate_preview_key,
    validate_proxy_key,
)

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
IMAGE_KEY = "images/2026/01/abcdef012345.png"
VIDEO_KEY = "videos/2026/01/abcdef012345.mp4"
AUDIO_KEY = "audios/2026/01/abcdef012345.mp3"
PREVIEW_KEY = "previews/2026/01/abcdef012345.jpg"
PROXY_KEY = "proxies/2026/01/abcdef012345.mp4"


def _expect_code(code: str, func: object, *args: object, **kwargs: object) -> CubbyError:
    with pytest.raises(CubbyError) as excinfo:
        func(*args, **kwargs)  # type: ignore[operator]
    assert excinfo.value.code == code
    return excinfo.value


def test_media_type_for_mime() -> None:
    assert media_type_for_mime("image/png") == "image"
    assert media_type_for_mime(" VIDEO/MP4 ") == "video"
    assert media_type_for_mime("audio/mpeg") == "audio"
    assert media_type_for_mime("application/pdf") is None
    assert media_type_for_mime("image/gif") is None


def test_validate_mime_for_purpose() -> None:
    for mime, expected in (
        (" IMAGE/PNG ", "image/png"),
        ("video/mp4", "video/mp4"),
        ("audio/flac", "audio/flac"),
    ):
        assert validate_mime_for_purpose("asset", mime) == expected
        assert validate_mime_for_purpose("asset", mime, media_type_for_mime(mime)) == expected
    assert validate_mime_for_purpose("preview", "image/webp") == "image/webp"
    assert validate_mime_for_purpose("preview", "image/jpeg", "video") == "image/jpeg"
    assert validate_mime_for_purpose("proxy", "video/webm") == "video/webm"
    assert validate_mime_for_purpose("proxy", "audio/ogg", "audio") == "audio/ogg"

    _expect_code("INVALID_ARGUMENT", validate_mime_for_purpose, "thumb", "image/png")
    _expect_code("UNSUPPORTED_MEDIA", validate_mime_for_purpose, "asset", "image/gif")
    _expect_code("UNSUPPORTED_MEDIA", validate_mime_for_purpose, "preview", "video/mp4")
    _expect_code("UNSUPPORTED_MEDIA", validate_mime_for_purpose, "proxy", "image/png")
    _expect_code("UNSUPPORTED_MEDIA", validate_mime_for_purpose, "proxy", "image/jpeg", "video")
    _expect_code("INVALID_ARGUMENT", validate_mime_for_purpose, "asset", "image/png", "video")
    _expect_code("INVALID_ARGUMENT", validate_mime_for_purpose, "preview", "image/png", "image")
    _expect_code("INVALID_ARGUMENT", validate_mime_for_purpose, "preview", "image/png", "unknown")
    _expect_code("INVALID_ARGUMENT", validate_mime_for_purpose, "proxy", "video/mp4", "audio")


def test_extension_for_mime() -> None:
    assert extension_for_mime("image/jpeg") == "jpg"
    assert extension_for_mime(" IMAGE/PNG ") == "png"
    assert extension_for_mime("video/quicktime") == "mov"
    assert extension_for_mime("audio/mp4") == "m4a"
    _expect_code("UNSUPPORTED_MEDIA", extension_for_mime, "text/plain")


def test_generate_object_key_formats() -> None:
    key = generate_object_key("asset", "image/png", now=NOW)
    assert re_match(OBJECT_KEY_RE, key)
    assert key.startswith("images/2026/01/") and key.endswith(".png")
    assert generate_object_key("asset", "video/mp4", media_type="video", now=NOW).startswith("videos/2026/01/")
    assert generate_object_key("asset", "audio/mpeg", media_type="audio", now=NOW).startswith("audios/2026/01/")
    assert generate_object_key("asset", "video/quicktime", now=NOW).endswith(".mov")
    assert generate_object_key("preview", "image/webp", now=NOW).startswith("previews/2026/01/")
    assert generate_object_key("proxy", "video/mp4", now=NOW).startswith("proxies/2026/01/")
    assert generate_object_key("proxy", "audio/wav", media_type="audio", now=NOW).endswith(".wav")

    generated = {generate_object_key("asset", "image/png", now=NOW) for _ in range(5)}
    assert len(generated) == 5
    key_without_now = generate_object_key("asset", "image/png")
    assert re_match(OBJECT_KEY_RE, key_without_now)

    _expect_code("UNSUPPORTED_MEDIA", generate_object_key, "asset", "image/gif", now=NOW)
    _expect_code("INVALID_ARGUMENT", generate_object_key, "asset", "image/png", media_type="video", now=NOW)
    _expect_code("INVALID_ARGUMENT", generate_object_key, "bad", "image/png", now=NOW)


def re_match(pattern: re.Pattern[str], value: str) -> bool:
    return pattern.fullmatch(value) is not None


def test_validate_object_key() -> None:
    assert validate_object_key(IMAGE_KEY) == IMAGE_KEY
    assert validate_object_key(PREVIEW_KEY) == PREVIEW_KEY
    for bad in (
        "",
        "images/2026/01/ABCDEF012345.png",
        "images/2026/01/abcdef01234.png",
        "images/2026/1/abcdef012345.png",
        "images/../../abcdef012345.png",
        "other/2026/01/abcdef012345.png",
        "images/2026/01/abcdef012345.PNG",
        "images/2026/01/abcdef012345.toolong",
    ):
        error = _expect_code("INVALID_ARGUMENT", validate_object_key, bad)
        assert error.details["reason"] == "invalid_object_key"


def test_validate_asset_key() -> None:
    assert validate_asset_key(IMAGE_KEY) == IMAGE_KEY
    assert validate_asset_key(VIDEO_KEY, "video") == VIDEO_KEY
    assert validate_asset_key(AUDIO_KEY, "audio") == AUDIO_KEY
    _expect_code("INVALID_ARGUMENT", validate_asset_key, PREVIEW_KEY)
    _expect_code("INVALID_ARGUMENT", validate_asset_key, IMAGE_KEY, "video")
    _expect_code("INVALID_ARGUMENT", validate_asset_key, VIDEO_KEY, "unknown")
    _expect_code("INVALID_ARGUMENT", validate_asset_key, "bad")


def test_validate_preview_and_proxy_keys() -> None:
    assert validate_preview_key(PREVIEW_KEY) == PREVIEW_KEY
    assert validate_proxy_key(PROXY_KEY) == PROXY_KEY
    _expect_code("INVALID_ARGUMENT", validate_preview_key, IMAGE_KEY)
    _expect_code("INVALID_ARGUMENT", validate_preview_key, "bad")
    _expect_code("INVALID_ARGUMENT", validate_proxy_key, IMAGE_KEY)
    _expect_code("INVALID_ARGUMENT", validate_proxy_key, "bad")
    assert ASSET_KEY_RE.fullmatch(IMAGE_KEY)
    assert PREVIEW_KEY_RE.fullmatch(PREVIEW_KEY)
    assert PROXY_KEY_RE.fullmatch(PROXY_KEY)


def test_object_path_resolves_inside_root(tmp_path: Path) -> None:
    root = tmp_path / "objects"
    path = object_path(root, IMAGE_KEY)
    assert path == (root / IMAGE_KEY).resolve()
    _expect_code("INVALID_ARGUMENT", object_path, root, "../escape.png")


def test_object_path_rejects_symlink_escape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "objects"
    link = root / IMAGE_KEY
    link.parent.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.png"
    outside.write_text("secret", encoding="utf-8")
    try:
        if link.exists() or link.is_symlink():
            link.unlink()
        os.symlink(outside, link)
        linked = True
    except (OSError, NotImplementedError):
        linked = False

    if linked:
        error = _expect_code("INVALID_ARGUMENT", object_path, root, IMAGE_KEY)
        assert error.details["reason"] == "invalid_object_key"
        return

    original_resolve = Path.resolve

    def fake_resolve(self: Path, *args: object, **kwargs: object) -> Path:
        if self.name == link.name:
            return outside
        return original_resolve(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    error = _expect_code("INVALID_ARGUMENT", object_path, root, IMAGE_KEY)
    assert error.details["reason"] == "invalid_object_key"
