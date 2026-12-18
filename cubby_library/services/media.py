"""对象媒体校验：key→mime、preview/proxy 约束与图片维度探测（docs/03 §2.1–2.2）。"""

from __future__ import annotations

import io

from PIL import Image, UnidentifiedImageError

from cubby_library.errors import CubbyError
from cubby_library.storage.object_keys import media_type_for_mime, mime_for_object_key
from cubby_library.storage.objects import ObjectStore
from cubby_library.validation.common import field_error, raise_invalid

_FORMAT_MIMES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


def media_mime_for_key(object_key: str, field: str) -> str:
    """按对象 key 扩展名取 mime；非法 key 转为字段级 INVALID_ARGUMENT。"""
    try:
        return mime_for_object_key(object_key)
    except CubbyError as exc:
        if exc.code == "INVALID_ARGUMENT":
            raise
        raise_invalid([field_error(field, "invalid", exc.message, "使用 get_upload_url 生成的对象 key")])


def _require_object(objects: ObjectStore, object_key: str, field: str) -> int:
    if not objects.exists(object_key):
        raise_invalid([field_error(field, "invalid", f"{field} 对应对象不存在", "先通过 get_upload_url 上传对象")])
    return objects.size_bytes(object_key)


def probe_asset_object(objects: ObjectStore, media_type: str, asset_key: str) -> tuple[str, int]:
    """校验原对象存在、扩展名与 media_type 一致且非空，返回 (mime, size_bytes)。"""
    mime = media_mime_for_key(asset_key, "asset_key")
    if media_type_for_mime(mime) != media_type:
        raise_invalid([field_error("asset_key", "invalid", "asset_key 扩展名与 media_type 不一致", "检查上传文件格式")])
    size = _require_object(objects, asset_key, "asset_key")
    if size < 1:
        raise_invalid([field_error("asset_key", "invalid", "对象文件为空", "重新上传非空文件")])
    return mime, size


def validate_preview_object(objects: ObjectStore, preview_key: str, field: str = "preview_key") -> str:
    """校验 preview 对象为已上传的图片并返回 mime。"""
    mime = media_mime_for_key(preview_key, field)
    if mime not in {"image/jpeg", "image/png", "image/webp"}:
        raise_invalid([field_error(field, "invalid", "preview 必须是图片对象", "上传 purpose=preview 的图片")])
    _require_object(objects, preview_key, field)
    return mime


def validate_proxy_object(objects: ObjectStore, proxy_key: str, media_type: str, field: str = "proxy_key") -> str:
    """校验 proxy 对象为已上传且与 media_type 匹配的音视频对象。"""
    mime = media_mime_for_key(proxy_key, field)
    derived = media_type_for_mime(mime)
    if derived is None or derived == "image" or derived != media_type:
        raise_invalid([field_error(field, "invalid", "proxy 类型与 media_type 不一致", "上传音视频代理文件")])
    _require_object(objects, proxy_key, field)
    return mime


def image_dimensions(data: bytes, expected_mime: str) -> tuple[int, int]:
    """用 Pillow 完整解码图片并校验实际格式与 mime 一致，返回宽高。"""
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            actual_mime = _FORMAT_MIMES.get(str(image.format))
            width, height = image.size
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise CubbyError("UNSUPPORTED_MEDIA", "图片解码失败", hint="上传有效的 JPEG/PNG/WebP 图片") from exc
    if actual_mime != expected_mime:
        raise CubbyError("UNSUPPORTED_MEDIA", "图片实际格式与 mime 不一致", hint="检查文件扩展名与请求 mime")
    if width < 1 or height < 1:
        raise CubbyError("UNSUPPORTED_MEDIA", "图片尺寸非法", hint="上传有效尺寸的图片")
    return width, height
