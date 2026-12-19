"""配置加载：环境默认值 → config/cubby.json → CUBBY_* 环境变量覆盖（docs/03 §3）。"""

from __future__ import annotations

import copy
import ipaddress
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cubby_library.errors import CubbyError
from cubby_library.runtime import current_environment
from cubby_library.validation.common import field_error
from cubby_library.validation.limits import ValidationLimits
from cubby_library.validation.schemas import validate_schema

DEFAULT_CONFIG_DATA: dict[str, Any] = {
    "server": {
        "host": "127.0.0.1",
        "port": 8765,
        "file_port": 8766,
        "open_browser": True,
        "public_host": None,
    },
    "storage": {"max_upload_mb": 2048, "max_json_body_kb": 1024},
    "vector": {"mode": "on", "text_model": "bge-small-zh-v1.5", "image_model": "chinese-clip-vit-b16"},
    "validation": {
        "caption_min": 2,
        "caption_max": 120,
        "description_min": 20,
        "description_max": 4000,
        "max_tags": 20,
        "tag_max_len": 40,
        "max_attributes": 20,
    },
    "retention": {"usage_days": 90, "audit_days": 365},
}
_ENVIRONMENT_SERVER_PORTS: dict[str, dict[str, int]] = {
    "prod": {"port": 8765, "file_port": 8766},
    "dev": {"port": 8865, "file_port": 8866},
}


@dataclass(frozen=True)
class ServerConfig:
    host: str
    port: int
    file_port: int
    open_browser: bool
    public_host: str | None = None


@dataclass(frozen=True)
class StorageConfig:
    max_upload_mb: int
    max_json_body_kb: int


@dataclass(frozen=True)
class VectorConfig:
    mode: str
    text_model: str
    image_model: str


@dataclass(frozen=True)
class RetentionConfig:
    usage_days: int
    audit_days: int


@dataclass(frozen=True)
class Config:
    server: ServerConfig
    storage: StorageConfig
    vector: VectorConfig
    validation: ValidationLimits
    retention: RetentionConfig


def default_config_data(environment: str = "prod") -> dict[str, Any]:
    if environment not in _ENVIRONMENT_SERVER_PORTS:
        raise CubbyError("CONFIG_ERROR", f"无效的环境：{environment}", hint="环境只能是 prod 或 dev")
    data = copy.deepcopy(DEFAULT_CONFIG_DATA)
    data["server"].update(_ENVIRONMENT_SERVER_PORTS[environment])
    return data


def config_path(home: Path) -> Path:
    return home / "config" / "cubby.json"


def _config_error(errors: list[dict[str, str]], message: str = "配置非法") -> CubbyError:
    return CubbyError(
        "CONFIG_ERROR", message, hint="修正 config/cubby.json 或 CUBBY_* 环境变量", details={"errors": errors}
    )


def _merge_known(default: dict[str, Any], user: object, prefix: str, errors: list[dict[str, str]]) -> dict[str, Any]:
    if not isinstance(user, dict):
        errors.append(field_error(prefix, "type", "配置段必须是对象", "使用 JSON 对象"))
        return copy.deepcopy(default)
    merged = copy.deepcopy(default)
    for key, value in user.items():
        field = f"{prefix}.{key}"
        if key not in default:
            errors.append(field_error(field, "unknown_key", f"未知配置键：{field}", "移除该键或查看 docs/03 §3"))
            continue
        if isinstance(default[key], dict):
            merged[key] = _merge_known(default[key], value, field, errors)
        else:
            merged[key] = value
    return merged


def _merge_file_data(default: dict[str, Any], raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise _config_error([field_error("$", "type", "配置文件顶层必须是对象", "使用 JSON 对象")])
    errors: list[dict[str, str]] = []
    merged = copy.deepcopy(default)
    for key, value in raw.items():
        if key not in default:
            errors.append(field_error(key, "unknown_key", f"未知配置键：{key}", "移除该键或查看 docs/03 §3"))
            continue
        if isinstance(default[key], dict):
            merged[key] = _merge_known(default[key], value, key, errors)
        else:
            merged[key] = value
    if errors:
        raise _config_error(errors)
    return merged


def _parse_env_int(env: Mapping[str, str], name: str, errors: list[dict[str, str]]) -> int | None:
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return None
    text = str(raw).strip()
    if "_" in text:
        errors.append(field_error(name, "type", f"{name} 必须是整数", "使用数字端口"))
        return None
    try:
        return int(text)
    except ValueError:
        errors.append(field_error(name, "type", f"{name} 必须是整数", "使用数字端口"))
        return None


def _apply_env(data: dict[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    host = env.get("CUBBY_HOST")
    if host is not None and host.strip():
        data["server"]["host"] = host.strip()
    port = _parse_env_int(env, "CUBBY_PORT", errors)
    if port is not None:
        data["server"]["port"] = port
    file_port = _parse_env_int(env, "CUBBY_FILE_PORT", errors)
    if file_port is not None:
        data["server"]["file_port"] = file_port
    mode = env.get("CUBBY_VECTOR_MODE")
    if mode is not None and mode.strip():
        data["vector"]["mode"] = mode.strip().lower()
    open_browser = env.get("CUBBY_OPEN_BROWSER")
    if open_browser is not None and open_browser.strip():
        value = open_browser.strip()
        if value in {"1", "0"}:
            data["server"]["open_browser"] = value == "1"
        else:
            errors.append(field_error("CUBBY_OPEN_BROWSER", "enum", "CUBBY_OPEN_BROWSER 只能是 1 或 0", "设为 1 或 0"))
    if errors:
        raise _config_error(errors)
    return data


def _public_host_is_valid(value: str) -> bool:
    """public_host 仅允许 host[:port] 或 http(s)://host[:port]（可带路径，不含用户名/查询/片段）。"""
    text = value.strip()
    if not text or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return False
    if any(ch in text for ch in "?#@\\"):
        return False
    rest = text.split("://", 1)[1] if "://" in text else text
    if "://" in text and text.split("://", 1)[0].lower() not in {"http", "https"}:
        return False
    authority = rest.split("/", 1)[0]
    if not authority or authority.endswith(":"):
        return False
    if authority.count(":") > 1 and not authority.startswith("["):
        try:
            ipaddress.IPv6Address(authority)
        except ValueError:
            return False
        return True
    try:
        parsed = urlsplit(f"//{authority}")
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return False
    if not hostname or not hostname.isascii():
        return False
    return port != 0


def _semantic_errors(data: dict[str, Any]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    server = data["server"]
    if server["port"] == server["file_port"]:
        errors.append(field_error("server.file_port", "invalid", "主端口与文件端口不能相同", "分别设置不同端口"))
    public_host = server.get("public_host")
    if isinstance(public_host, str) and not _public_host_is_valid(public_host):
        errors.append(
            field_error(
                "server.public_host",
                "invalid",
                "server.public_host 不是合法的主机名或 URL",
                "使用 host[:port] 或 http(s)://host[:port]，如 192.168.1.5:8765 或 https://cubby.example.com",
            )
        )
    validation = data["validation"]
    for low, high, name in (
        ("caption_min", "caption_max", "caption"),
        ("description_min", "description_max", "description"),
    ):
        if validation[low] > validation[high]:
            errors.append(field_error(f"validation.{low}", "invalid", f"{name} 下限不能大于上限", "调整上下限"))
    return errors


def _build_config(data: dict[str, Any]) -> Config:
    server = data["server"]
    storage = data["storage"]
    vector = data["vector"]
    validation = data["validation"]
    retention = data["retention"]
    return Config(
        server=ServerConfig(
            host=str(server["host"]),
            port=int(server["port"]),
            file_port=int(server["file_port"]),
            open_browser=bool(server["open_browser"]),
            public_host=str(server["public_host"]) if server.get("public_host") else None,
        ),
        storage=StorageConfig(
            max_upload_mb=int(storage["max_upload_mb"]),
            max_json_body_kb=int(storage["max_json_body_kb"]),
        ),
        vector=VectorConfig(
            mode=str(vector["mode"]),
            text_model=str(vector["text_model"]),
            image_model=str(vector["image_model"]),
        ),
        validation=ValidationLimits(
            caption_min=int(validation["caption_min"]),
            caption_max=int(validation["caption_max"]),
            description_min=int(validation["description_min"]),
            description_max=int(validation["description_max"]),
            max_tags=int(validation["max_tags"]),
            tag_max_len=int(validation["tag_max_len"]),
            max_attributes=int(validation["max_attributes"]),
        ),
        retention=RetentionConfig(
            usage_days=int(retention["usage_days"]),
            audit_days=int(retention["audit_days"]),
        ),
    )


def load_config(home: Path, env: Mapping[str, str] | None = None) -> Config:
    """加载有效配置；环境变量 CUBBY_ENV 选择 prod/dev 默认值，其余错误统一抛 CONFIG_ERROR。"""
    effective_env = os.environ if env is None else env
    data = default_config_data(current_environment(effective_env))
    path = config_path(home)
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise _config_error(
                [field_error("$", "invalid", "配置文件无法读取或不是合法 JSON", "修正 cubby.json")]
            ) from exc
        data = _merge_file_data(data, raw)
    data = _apply_env(data, effective_env)
    try:
        validate_schema("config.json", data)
    except CubbyError as exc:
        raise CubbyError("CONFIG_ERROR", "配置字段不符合 Schema", hint=exc.hint, details=exc.details) from exc
    errors = _semantic_errors(data)
    if errors:
        raise _config_error(errors)
    return _build_config(data)
