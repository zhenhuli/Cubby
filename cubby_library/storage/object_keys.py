"""对象 key 规则：服务端生成、格式校验与对象路径解析（docs/03 §1）。"""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime
from pathlib import Path

from cubby_library.errors import CubbyError

OBJECT_KEY_RE = re.compile(r"^(images|videos|audios|previews|proxies)/\d{4}/\d{2}/[0-9a-f]{12}\.[a-z0-9]{2,5}$")
ASSET_KEY_RE = re.compile(r"^(images|videos|audios)/\d{4}/\d{2}/[0-9a-f]{12}\.[a-z0-9]{2,5}$")
PREVIEW_KEY_RE = re.compile(r"^previews/\d{4}/\d{2}/[0-9a-f]{12}\.[a-z0-9]{2,5}$")
PROXY_KEY_RE = re.compile(r"^proxies/\d{4}/\d{2}/[0-9a-f]{12}\.[a-z0-9]{2,5}$")
_MIME_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/quicktime": "mov",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/mp4": "m4a",
    "audio/flac": "flac",
    "audio/ogg": "ogg",
}
_ASSET_MIMES = set(_MIME_EXTENSIONS)
_PREVIEW_MIMES = {"image/jpeg", "image/png", "image/webp"}
_PROXY_MIMES = {mime for mime in _ASSET_MIMES if not mime.startswith("image/")}
_DIR_BY_MEDIA = {"image": "images", "video": "videos", "audio": "audios"}
_PURPOSE_KINDS = {"preview": "previews", "proxy": "proxies"}


def mime_for_extension(ext: str) -> str:
    """按扩展名反查白名单 mime；未知扩展名抛 UNSUPPORTED_MEDIA。"""
    normalized = ext.strip().lower()
    reverse = {extension: mime for mime, extension in _MIME_EXTENSIONS.items()}
    try:
        return reverse[normalized]
    except KeyError as exc:
        raise CubbyError("UNSUPPORTED_MEDIA", "不支持的文件扩展名", hint="使用契约白名单中的格式") from exc


def mime_for_object_key(key: str) -> str:
    """按对象 key 扩展名推导 mime；非法 key 抛 INVALID_ARGUMENT，未知扩展名抛 UNSUPPORTED_MEDIA。"""
    validate_object_key(key)
    return mime_for_extension(key.rsplit(".", 1)[-1])


def media_type_for_mime(mime: str) -> str | None:
    """按 mime 前缀返回媒体类型；非白名单返回 None。"""
    normalized = mime.strip().lower()
    if normalized not in _ASSET_MIMES:
        return None
    if normalized.startswith("image/"):
        return "image"
    if normalized.startswith("video/"):
        return "video"
    return "audio"


def validate_mime_for_purpose(purpose: str, mime: str, media_type: str | None = None) -> str:
    """校验 mime 是否允许用于该 purpose，并返回规范化 mime。"""
    normalized = mime.strip().lower()
    if purpose not in {"asset", "preview", "proxy"}:
        raise CubbyError("INVALID_ARGUMENT", "上传用途非法", hint="purpose 只能是 asset/preview/proxy")
    if purpose == "asset":
        allowed = normalized in _ASSET_MIMES
    elif purpose == "preview":
        allowed = normalized in _PREVIEW_MIMES
    else:
        allowed = normalized in _PROXY_MIMES
    if not allowed:
        raise CubbyError("UNSUPPORTED_MEDIA", "不支持的媒体类型", hint="使用契约白名单中的 mime")
    derived = media_type_for_mime(normalized)
    if media_type is not None:
        if purpose == "preview":
            if media_type == "image":
                raise CubbyError("INVALID_ARGUMENT", "图片不需要 preview 对象", hint="图片直接使用原图")
            if media_type not in {"video", "audio"}:
                raise CubbyError("INVALID_ARGUMENT", "preview 仅用于视频或音频封面", hint="检查 media_type")
        elif derived != media_type:
            raise CubbyError("INVALID_ARGUMENT", "mime 与 media_type 不一致", hint="检查文件类型与 media_type")
    return normalized


def extension_for_mime(mime: str) -> str:
    normalized = mime.strip().lower()
    try:
        return _MIME_EXTENSIONS[normalized]
    except KeyError as exc:
        raise CubbyError("UNSUPPORTED_MEDIA", "不支持的媒体类型", hint="使用契约白名单中的 mime") from exc


def generate_object_key(
    purpose: str,
    mime: str,
    *,
    media_type: str | None = None,
    now: datetime | None = None,
) -> str:
    """生成系统统一规则对象 key：<kind>/yyyy/mm/<12hex>.<ext>。"""
    normalized_mime = validate_mime_for_purpose(purpose, mime, media_type)
    if purpose == "asset":
        kind_media = media_type or media_type_for_mime(normalized_mime)
        if kind_media is None:
            raise CubbyError("UNSUPPORTED_MEDIA", "无法确定媒体类型", hint="使用白名单 mime")
        kind = _DIR_BY_MEDIA[kind_media]
    else:
        kind = _PURPOSE_KINDS[purpose]
    moment = now or datetime.now(UTC)
    ext = extension_for_mime(normalized_mime)
    token = secrets.token_hex(6)
    return f"{kind}/{moment.year:04d}/{moment.month:02d}/{token}.{ext}"


def validate_object_key(key: str) -> str:
    """校验对象 key 格式；非法抛 INVALID_ARGUMENT。"""
    if not isinstance(key, str) or not OBJECT_KEY_RE.fullmatch(key):
        raise CubbyError(
            "INVALID_ARGUMENT",
            "对象 key 非法",
            hint="对象 key 只能由 get_upload_url 生成",
            details={"reason": "invalid_object_key"},
        )
    return key


def validate_asset_key(key: str, media_type: str | None = None) -> str:
    """校验原对象 key 且目录与 media_type 一致。"""
    validate_object_key(key)
    if not ASSET_KEY_RE.fullmatch(key):
        raise CubbyError("INVALID_ARGUMENT", "原对象 key 非法", details={"reason": "invalid_object_key"})
    if media_type is not None:
        expected = _DIR_BY_MEDIA.get(media_type)
        if expected is None or not key.startswith(f"{expected}/"):
            raise CubbyError(
                "INVALID_ARGUMENT", "asset_key 与 media_type 不一致", details={"reason": "invalid_object_key"}
            )
    return key


def validate_preview_key(key: str) -> str:
    if not PREVIEW_KEY_RE.fullmatch(key):
        raise CubbyError("INVALID_ARGUMENT", "preview_key 非法", details={"reason": "invalid_object_key"})
    return key


def validate_proxy_key(key: str) -> str:
    if not PROXY_KEY_RE.fullmatch(key):
        raise CubbyError("INVALID_ARGUMENT", "proxy_key 非法", details={"reason": "invalid_object_key"})
    return key


def validate_object_for_mime(purpose: str, object_key: str, mime: str) -> str:
    """校验 purpose/object_key/mime 组合一致（文件通道与上传签名共用），返回规范化 mime。"""
    normalized = validate_mime_for_purpose(purpose, mime)
    if purpose == "asset":
        validate_asset_key(object_key, media_type_for_mime(normalized))
    elif purpose == "preview":
        validate_preview_key(object_key)
    else:
        validate_proxy_key(object_key)
    actual_ext = object_key.rsplit(".", 1)[-1]
    if actual_ext != extension_for_mime(normalized):
        raise CubbyError(
            "UNSUPPORTED_MEDIA",
            "对象扩展名与 mime 不一致",
            hint="重新申请上传地址以获取受支持的对象 key",
        )
    return normalized


def object_path(objects_root: Path, key: str) -> Path:
    """将 key 解析为 objects 目录内安全路径，防止穿越与符号链接逃逸。"""
    validate_object_key(key)
    root = objects_root.resolve()
    candidate = (root / key).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise CubbyError("INVALID_ARGUMENT", "对象路径越界", details={"reason": "invalid_object_key"}) from exc
    return candidate
