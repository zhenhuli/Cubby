"""会话密钥文件管理与 Cookie / 文件通道签名子密钥派生（docs/03 §3、§6）。"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from contextlib import suppress
from pathlib import Path

from cubby_library.errors import CubbyError

SESSION_SECRET_FILENAME = "session-secret.txt"
_MIN_SECRET_LENGTH = 32
_COOKIE_KEY_LABEL = b"cubby:cookie-session"
_FILE_KEY_LABEL = b"cubby:file-channel"


def session_secret_path(home: Path) -> Path:
    """config/session-secret.txt 的固定位置。"""
    return home / "config" / SESSION_SECRET_FILENAME


def _secret_error(message: str, hint: str) -> CubbyError:
    return CubbyError("CONFIG_ERROR", message, hint=hint)


def _read_secret(path: Path) -> bytes:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as exc:
        raise CubbyError("STORAGE_ERROR", "读取会话密钥失败", hint="检查 config/session-secret.txt 权限") from exc
    if len(text) < _MIN_SECRET_LENGTH:
        raise _secret_error("会话密钥文件无效", "删除 config/session-secret.txt 后重启以自动重新生成")
    return text.encode("utf-8")


def _exclusive_write(path: Path, secret_text: str) -> bool:
    """独占写入密钥文件；目标已存在返回 False。"""
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write(secret_text + "\n")
    except FileExistsError:
        return False
    with suppress(OSError):
        path.chmod(0o600)
    return True


def _publish_secret(path: Path, secret_text: str) -> bool:
    """先写临时文件再以硬链接原子发布完整内容；目标已存在返回 False（由调用方读取既有密钥）。"""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        with tmp.open("x", encoding="utf-8") as handle:
            handle.write(secret_text + "\n")
        with suppress(OSError):
            tmp.chmod(0o600)
        try:
            os.link(tmp, path)
            return True
        except FileExistsError:
            return False
        except OSError:
            # 个别文件系统不支持硬链接：退回独占创建。
            return _exclusive_write(path, secret_text)
    finally:
        with suppress(OSError):
            tmp.unlink()


def _create_secret(path: Path) -> bytes:
    secret_text = secrets.token_hex(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        published = _publish_secret(path, secret_text)
    except OSError as exc:
        raise CubbyError("STORAGE_ERROR", "写入会话密钥失败", hint="检查 config/ 目录权限") from exc
    if not published:
        return _read_secret(path)
    return secret_text.encode("utf-8")


def load_or_create_secret(home: Path) -> bytes:
    """读取会话密钥；首次启动不存在时自动生成并落盘。"""
    path = session_secret_path(home)
    if path.exists():
        return _read_secret(path)
    return _create_secret(path)


def derive_key(master: bytes, label: bytes) -> bytes:
    """以主密钥做 HMAC 派生不同用途的子密钥，避免 Cookie 与文件通道复用同一密钥。"""
    return hmac.new(master, label, hashlib.sha256).digest()


def cookie_signing_key(master: bytes) -> bytes:
    return derive_key(master, _COOKIE_KEY_LABEL)


def file_signing_key(master: bytes) -> bytes:
    return derive_key(master, _FILE_KEY_LABEL)
