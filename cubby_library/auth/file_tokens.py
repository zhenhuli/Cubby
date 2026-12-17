"""8766 文件通道限时签名令牌与上传单次使用登记（docs/03 §6.7、docs/04 §1.1）。"""

from __future__ import annotations

import json
import secrets
import threading
import time
from dataclasses import dataclass

from cubby_library.auth.encoding import decode_signed_payload, encode_signed_payload
from cubby_library.errors import CubbyError
from cubby_library.storage.object_keys import validate_object_for_mime

FILE_TOKEN_TTL_SECONDS = 900
FILE_PURPOSES = ("asset", "preview", "proxy")
FILE_OPS = ("upload", "download")
_MIN_UPLOAD_BYTES = 1024
_UPLOAD_BYTES_SLACK = 1024
_REQUIRED_KEYS = frozenset({"purpose", "object_key", "mime", "max_bytes", "exp", "jti", "op"})


@dataclass(frozen=True)
class FileToken:
    """文件通道签名令牌载荷。"""

    purpose: str
    object_key: str
    mime: str
    max_bytes: int
    exp: int
    jti: str
    op: str


def token_unauthorized() -> CubbyError:
    """统一的签名令牌无效错误；不向未授权方暴露过期/重复使用等细节。"""
    return CubbyError("UNAUTHORIZED", "签名令牌无效或已过期", hint="重新申请上传或下载地址")


def compute_upload_max_bytes(declared_size: int) -> int:
    """上传令牌允许的最大字节数：max(声明 size, 1024) + 1024。"""
    if isinstance(declared_size, bool) or not isinstance(declared_size, int) or declared_size < 0:
        raise CubbyError(
            "INVALID_ARGUMENT",
            "声明的文件大小必须是非负整数",
            details={"field": "size_bytes", "code": "range"},
        )
    return max(declared_size, _MIN_UPLOAD_BYTES) + _UPLOAD_BYTES_SLACK


def _build_payload(
    *,
    purpose: str,
    op: str,
    object_key: str,
    mime: str,
    max_bytes: int,
    ttl_seconds: int,
    now: float | None,
    jti: str | None,
) -> dict[str, object]:
    if purpose not in FILE_PURPOSES:
        raise CubbyError("INVALID_ARGUMENT", "purpose 只能是 asset/preview/proxy", details={"field": "purpose"})
    if op not in FILE_OPS:
        raise CubbyError("INVALID_ARGUMENT", "op 只能是 upload/download", details={"field": "op"})
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds < 1:
        raise CubbyError("INVALID_ARGUMENT", "ttl_seconds 必须为正整数", details={"field": "ttl_seconds"})
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise CubbyError("INVALID_ARGUMENT", "max_bytes 必须为正整数", details={"field": "max_bytes"})
    stamp = int(now if now is not None else time.time())
    token_jti = secrets.token_urlsafe(16) if jti is None else jti
    if not isinstance(token_jti, str) or not token_jti:
        raise CubbyError("INVALID_ARGUMENT", "jti 不能为空", details={"field": "jti"})
    return {
        "purpose": purpose,
        "object_key": object_key,
        "mime": mime,
        "max_bytes": max_bytes,
        "exp": stamp + ttl_seconds,
        "jti": token_jti,
        "op": op,
    }


def issue_file_token(
    key: bytes,
    *,
    purpose: str,
    object_key: str,
    mime: str,
    max_bytes: int,
    op: str,
    ttl_seconds: int = FILE_TOKEN_TTL_SECONDS,
    now: float | None = None,
    jti: str | None = None,
) -> str:
    """签发 8766 上传/下载签名令牌；写入前校验 purpose/object_key/mime 一致性。"""
    normalized_mime = validate_object_for_mime(purpose, object_key, mime)
    payload = _build_payload(
        purpose=purpose,
        op=op,
        object_key=object_key,
        mime=normalized_mime,
        max_bytes=max_bytes,
        ttl_seconds=ttl_seconds,
        now=now,
        jti=jti,
    )
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return encode_signed_payload(key, payload_json)


def _parse_payload(payload_json: str) -> FileToken:
    try:
        raw = json.loads(payload_json)
    except json.JSONDecodeError as exc:
        raise token_unauthorized() from exc
    if not isinstance(raw, dict) or set(raw.keys()) != _REQUIRED_KEYS:
        raise token_unauthorized()
    purpose = raw["purpose"]
    op = raw["op"]
    object_key = raw["object_key"]
    mime = raw["mime"]
    max_bytes = raw["max_bytes"]
    exp = raw["exp"]
    jti = raw["jti"]
    if not isinstance(purpose, str) or purpose not in FILE_PURPOSES:
        raise token_unauthorized()
    if not isinstance(op, str) or op not in FILE_OPS:
        raise token_unauthorized()
    if not isinstance(object_key, str) or not object_key or not isinstance(mime, str) or not mime:
        raise token_unauthorized()
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise token_unauthorized()
    if isinstance(exp, bool) or not isinstance(exp, int) or exp <= 0:
        raise token_unauthorized()
    if not isinstance(jti, str) or not jti:
        raise token_unauthorized()
    return FileToken(
        purpose=purpose,
        object_key=object_key,
        mime=mime,
        max_bytes=max_bytes,
        exp=exp,
        jti=jti,
        op=op,
    )


def verify_file_token(
    key: bytes,
    token: str,
    *,
    op: str | None = None,
    now: float | None = None,
) -> FileToken:
    """校验签名、过期时间、操作类型与对象 key/mime 组合。"""
    try:
        payload_json = decode_signed_payload(key, token)
    except ValueError as exc:
        raise token_unauthorized() from exc
    payload = _parse_payload(payload_json)
    current = time.time() if now is None else now
    if current >= payload.exp:
        raise token_unauthorized()
    if op is not None and payload.op != op:
        raise token_unauthorized()
    validate_object_for_mime(payload.purpose, payload.object_key, payload.mime)
    return payload


class JtiRegistry:
    """已使用上传令牌 jti 的内存登记表：单次使用，过期条目自动清理。"""

    def __init__(self) -> None:
        self._used: dict[str, int] = {}
        self._lock = threading.Lock()

    def _prune_locked(self, now: float) -> None:
        expired = [key for key, exp in self._used.items() if exp <= now]
        for key in expired:
            del self._used[key]

    def consume(self, jti: str, exp: int, *, now: float) -> bool:
        """首次使用返回 True 并登记；重复使用返回 False。"""
        with self._lock:
            self._prune_locked(now)
            if jti in self._used:
                return False
            self._used[jti] = exp
            return True
