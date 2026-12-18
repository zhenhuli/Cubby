"""签名文件通道 URL 申请服务（get_upload_url / get_download_url，docs/04 §1.2、§2）。"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cubby_library.auth.file_tokens import (
    FILE_TOKEN_TTL_SECONDS,
    compute_upload_max_bytes,
    issue_file_token,
)
from cubby_library.auth.keys import file_signing_key
from cubby_library.auth.principal import Principal, require_write
from cubby_library.config import Config
from cubby_library.errors import CubbyError
from cubby_library.services.variants import resolve_variant
from cubby_library.storage.assets import get_asset_row
from cubby_library.storage.db import connect, transaction
from cubby_library.storage.object_keys import (
    generate_object_key,
    validate_mime_for_purpose,
)
from cubby_library.storage.objects import ObjectStore
from cubby_library.storage.usage import record_usage
from cubby_library.validation.common import field_error, raise_invalid

_VARIANTS = ("original", "preview", "proxy")


def _authority_with_port(authority: str, port: int) -> str:
    if authority.startswith("["):
        closing = authority.find("]")
        if closing != -1:
            return authority if authority[closing + 1 :] else f"{authority}:{port}"
    if authority.count(":") > 1:
        return f"[{authority}]:{port}"
    if ":" not in authority:
        return f"{authority}:{port}"
    return authority


class TransferService:
    """为 MCP/CLI 签发 8766 上传与下载 URL，并记录下载用量。"""

    def __init__(
        self,
        *,
        config: Config,
        db_path: Path,
        objects_root: Path,
        session_key: bytes,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        self.db_path = db_path
        self.objects = ObjectStore(objects_root)
        self.session_key = session_key
        self.clock = clock if clock is not None else time.time

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def _file_base(self, request_host: str | None) -> str:
        public_host = self.config.server.public_host
        file_port = self.config.server.file_port
        if public_host:
            text = public_host.strip().rstrip("/")
            if "://" in text:
                parsed = urlsplit(text)
                scheme = parsed.scheme or "http"
                authority = parsed.netloc
            else:
                scheme = "http"
                authority = text.split("/", 1)[0]
            return f"{scheme}://{_authority_with_port(authority, file_port)}"
        raw_host = (request_host or f"127.0.0.1:{self.config.server.port}").strip()
        hostname = f"{raw_host.split(']')[0]}]" if raw_host.startswith("[") else raw_host.split(":")[0]
        return f"http://{hostname}:{file_port}"

    def _issue_upload(self, purpose: str, mime: str, size_bytes: int) -> tuple[str, str, str, int]:
        normalized_mime = validate_mime_for_purpose(purpose, mime)
        if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0:
            raise_invalid([field_error("size_bytes", "range", "size_bytes 必须是非负整数", "传文件字节数")])
        max_upload = self.config.storage.max_upload_mb * 1024 * 1024
        if size_bytes > max_upload:
            raise CubbyError(
                "PAYLOAD_TOO_LARGE",
                "文件超过上传大小上限",
                hint="缩小文件或调整 storage.max_upload_mb",
                details={"max_bytes": max_upload},
            )
        object_key = generate_object_key(purpose, normalized_mime, now=datetime.now(UTC))
        max_bytes = compute_upload_max_bytes(size_bytes)
        token = issue_file_token(
            file_signing_key(self.session_key),
            purpose=purpose,
            object_key=object_key,
            mime=normalized_mime,
            max_bytes=max_bytes,
            op="upload",
            now=self.clock(),
        )
        return object_key, normalized_mime, token, max_bytes

    def get_upload_url(
        self,
        principal: Principal,
        args: Mapping[str, Any],
        *,
        request_host: str | None,
    ) -> dict[str, Any]:
        require_write(principal)
        purpose = args.get("purpose")
        mime = args.get("mime")
        size_bytes = args.get("size_bytes")
        if not isinstance(purpose, str) or purpose not in {"asset", "preview", "proxy"}:
            raise_invalid([field_error("purpose", "enum", "purpose 只能是 asset/preview/proxy", "选择用途")])
        if not isinstance(mime, str) or not mime.strip():
            raise_invalid([field_error("mime", "required", "缺少 mime", "传文件 mime 类型")])
        if not isinstance(size_bytes, int) or isinstance(size_bytes, bool):
            raise_invalid([field_error("size_bytes", "type", "size_bytes 必须是整数", "传文件字节数")])
        object_key, normalized_mime, token, max_bytes = self._issue_upload(purpose, mime, size_bytes)
        upload_url = f"{self._file_base(request_host)}/upload/{token}"
        return {
            "upload_url": upload_url,
            "object_key": object_key,
            "purpose": purpose,
            "mime": normalized_mime,
            "max_bytes": max_bytes,
            "expires_in": FILE_TOKEN_TTL_SECONDS,
        }

    def get_download_url(
        self,
        principal: Principal,
        args: Mapping[str, Any],
        *,
        request_host: str | None,
    ) -> dict[str, Any]:
        asset_id = args.get("asset_id")
        if not isinstance(asset_id, str) or not asset_id:
            raise_invalid([field_error("asset_id", "required", "缺少 asset_id", "传资产 ID")])
        variant = args.get("variant", "original")
        if not isinstance(variant, str) or variant not in _VARIANTS:
            raise_invalid([field_error("variant", "enum", "variant 只能是 original/preview/proxy", "选择变体")])
        with self._connection() as conn:
            row = get_asset_row(conn, asset_id)
            if row is None:
                raise CubbyError("NOT_FOUND", "资产不存在", details={"asset_id": asset_id})
            resolved = resolve_variant(row, variant)
            if not self.objects.exists(resolved.object_key):
                raise CubbyError("NOT_FOUND", "对象不存在", details={"object_key": resolved.object_key})
            size = self.objects.size_bytes(resolved.object_key)
            token = issue_file_token(
                file_signing_key(self.session_key),
                purpose=resolved.purpose,
                object_key=resolved.object_key,
                mime=resolved.mime,
                max_bytes=max(1, size),
                op="download",
                now=self.clock(),
            )
            with transaction(conn):
                record_usage(
                    conn,
                    "download",
                    asset_id=asset_id,
                    actor=principal.actor,
                    meta={"variant": variant},
                )
        return {
            "download_url": f"{self._file_base(request_host)}/download/{token}",
            "object_key": resolved.object_key,
            "mime": resolved.mime,
            "size_bytes": size,
            "variant": variant,
            "expires_in": FILE_TOKEN_TTL_SECONDS,
            "suggested_filename": resolved.suggested_filename,
        }
