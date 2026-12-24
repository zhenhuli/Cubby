"""JSON Schema 加载、格式校验与字段级错误转换（contracts/schema 为唯一来源）。"""

from __future__ import annotations

import json
from collections import deque
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from jsonschema.exceptions import SchemaError, ValidationError  # type: ignore[import-untyped]
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012, SchemaRegistry

from cubby_library.errors import CubbyError
from cubby_library.resources import contracts_root
from cubby_library.validation.common import field_error, raise_invalid

SCHEMA_NAMES = (
    "asset_create.json",
    "asset_update.json",
    "asset.json",
    "asset_list.json",
    "search_request.json",
    "search_response.json",
    "vocabulary.json",
    "config.json",
)
_SCHEMA_URI_PREFIX = "https://cubby.local/schema/"
_VALIDATOR_CODES = {
    "type": ("type", "字段类型错误"),
    "enum": ("enum", "值不在允许范围"),
    "const": ("enum", "值不符合固定要求"),
    "not": ("invalid", "字段或字段组合不符合约束"),
    "minLength": ("min_length", "文本过短"),
    "maxLength": ("max_length", "文本过长"),
    "minItems": ("min_items", "条目过少"),
    "maxItems": ("max_items", "条目过多"),
    "minProperties": ("min_properties", "属性过少"),
    "maxProperties": ("max_properties", "属性过多"),
    "minimum": ("range", "数值小于下限"),
    "maximum": ("range", "数值超过上限"),
    "exclusiveMinimum": ("range", "数值必须大于下限"),
    "exclusiveMaximum": ("range", "数值必须小于上限"),
    "pattern": ("pattern", "格式不符合要求"),
    "multipleOf": ("range", "数值不符合步长要求"),
}


def default_schema_dir() -> Path:
    return contracts_root() / "schema"


def _schema_folder(schema_dir: str | None) -> Path:
    return Path(schema_dir).resolve() if schema_dir else default_schema_dir()


@cache
def _registry_for(folder: str) -> SchemaRegistry:
    """为目录下的 Schema 建立本地引用表，供 `$ref: "asset.json"` 等跨文件引用离线解析。"""
    resources: list[tuple[str, Any]] = []
    for path in sorted(Path(folder).glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            resource = Resource.from_contents(data, default_specification=DRAFT202012)
            resources.append((f"{_SCHEMA_URI_PREFIX}{path.name}", resource))
    return Registry().with_resources(resources)


@cache
def load_schema(name: str, schema_dir: str | None = None) -> dict[str, Any]:
    """加载并自检一个 Schema；缓存键包含目录，便于测试使用临时 Schema。"""
    folder = _schema_folder(schema_dir)
    path = folder / name
    if not path.is_file():
        raise CubbyError("CONFIG_ERROR", f"契约 Schema 缺失：{name}", hint="检查 contracts/schema 目录")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CubbyError("CONFIG_ERROR", f"契约 Schema 无法读取：{name}") from exc
    if not isinstance(data, dict):
        raise CubbyError("CONFIG_ERROR", f"契约 Schema 不是对象：{name}")
    try:
        Draft202012Validator.check_schema(data)
    except SchemaError as exc:
        raise CubbyError("CONFIG_ERROR", f"契约 Schema 非法：{name}", hint=exc.message) from exc
    return data


def _path_text(path: deque[Any]) -> str:
    return ".".join(str(part) for part in path)


def _required_error(error: ValidationError) -> list[dict[str, str]]:
    base = _path_text(error.absolute_path)
    instance = error.instance if isinstance(error.instance, dict) else {}
    required = error.validator_value if isinstance(error.validator_value, list) else []
    items: list[dict[str, str]] = []
    for name in required:
        if name not in instance:
            field = f"{base}.{name}" if base else str(name)
            items.append(field_error(field, "required", f"缺少必填字段：{name}", "补充该字段后重试"))
    return items


def _additional_error(error: ValidationError) -> list[dict[str, str]]:
    schema = error.schema if isinstance(error.schema, dict) else {}
    props = schema.get("properties", {}) if isinstance(schema.get("properties"), dict) else {}
    instance = error.instance if isinstance(error.instance, dict) else {}
    base = _path_text(error.absolute_path)
    items: list[dict[str, str]] = []
    for key in instance:
        if key not in props:
            field = f"{base}.{key}" if base else str(key)
            items.append(field_error(field, "unknown_field", f"未知字段：{key}", "移除该字段或查看 get_contract"))
    return items


def _schema_error_items(error: ValidationError) -> list[dict[str, str]]:
    if error.validator == "required":
        return _required_error(error)
    if error.validator == "additionalProperties":
        return _additional_error(error)
    code, message = _VALIDATOR_CODES.get(str(error.validator), ("invalid", "字段不符合 Schema 约束"))
    field = _path_text(error.absolute_path) or "$"
    return [field_error(field, code, message, "按 details.errors 修正字段后重试")]


def validate_payload_against_schema(schema: dict[str, Any], payload: object, *, guide: str = "ingest") -> None:
    """用内存中的 Schema 对象校验 payload（MCP 工具入参复用契约 Schema）。"""
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(payload), key=lambda err: [str(part) for part in err.absolute_path])
    if not errors:
        return
    field_errors: list[dict[str, str]] = []
    for error in errors:
        field_errors.extend(_schema_error_items(error))
    raise_invalid(field_errors, guide=guide)


def validate_schema(name: str, payload: object, *, schema_dir: str | None = None, guide: str = "ingest") -> None:
    """校验 payload；失败抛出统一 INVALID_ARGUMENT（details.errors，guide 指明对应契约指南）。"""
    schema = load_schema(name, schema_dir)
    folder = str(_schema_folder(schema_dir))
    validator = Draft202012Validator(schema, registry=_registry_for(folder))
    errors = sorted(validator.iter_errors(payload), key=lambda err: [str(part) for part in err.absolute_path])
    if not errors:
        return
    field_errors: list[dict[str, str]] = []
    for error in errors:
        field_errors.extend(_schema_error_items(error))
    raise_invalid(field_errors, guide=guide)
