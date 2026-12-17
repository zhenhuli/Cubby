"""签名令牌的 URL-safe Base64 与 HMAC-SHA256 编码基础（docs/03 §6）。"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re

_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def b64url_encode(data: bytes) -> str:
    """无填充 URL-safe Base64 编码。"""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    """严格解码无填充 URL-safe Base64；非法字符、长度或非规范编码抛 ValueError。"""
    if not text or not _B64URL_RE.fullmatch(text) or len(text) % 4 == 1:
        raise ValueError("invalid base64url text")
    padding = "=" * (-len(text) % 4)
    try:
        raw = base64.urlsafe_b64decode((text + padding).encode("ascii"))
    except (binascii.Error, ValueError) as exc:
        raise ValueError("invalid base64url text") from exc
    if b64url_encode(raw) != text:
        raise ValueError("non-canonical base64url text")
    return raw


def hmac_signature(key: bytes, segment: str) -> bytes:
    """对编码后的载荷段计算 HMAC-SHA256。"""
    return hmac.new(key, segment.encode("utf-8"), hashlib.sha256).digest()


def encode_signed_payload(key: bytes, payload_json: str) -> str:
    """生成 `<b64url(payload)>.<b64url(hmac)>` 形式的签名令牌。"""
    segment = b64url_encode(payload_json.encode("utf-8"))
    signature = b64url_encode(hmac_signature(key, segment))
    return f"{segment}.{signature}"


def decode_signed_payload(key: bytes, token: str) -> str:
    """校验签名并返回载荷 JSON 文本；格式或签名不合法抛 ValueError。"""
    if not isinstance(token, str) or token.count(".") != 1:
        raise ValueError("invalid signed token")
    segment, signature_text = token.split(".", 1)
    if not segment or not signature_text:
        raise ValueError("invalid signed token")
    try:
        signature = b64url_decode(signature_text)
    except ValueError as exc:
        raise ValueError("invalid signed token") from exc
    expected = hmac_signature(key, segment)
    if not hmac.compare_digest(expected, signature):
        raise ValueError("invalid signature")
    try:
        raw = b64url_decode(segment)
        return raw.decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("invalid payload encoding") from exc
