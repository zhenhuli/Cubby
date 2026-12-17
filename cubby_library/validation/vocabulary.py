"""核心词表加载与校验（仅作 Agent 参考，不参与入库拦截，docs/02 §6、03 §3）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from cubby_library.errors import CubbyError
from cubby_library.validation.common import field_error
from cubby_library.validation.normalize import normalize_tag, normalize_tags, normalize_text
from cubby_library.validation.schemas import validate_schema

DEFAULT_VOCABULARY: dict[str, Any] = {
    "version": 1,
    "groups": [],
    "aliases": {},
    "forbidden": [],
}


def vocabulary_path(home: Path) -> Path:
    return home / "config" / "vocabulary.json"


def default_vocabulary() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_VOCABULARY)


def _vocabulary_error(errors: list[dict[str, str]], message: str) -> CubbyError:
    return CubbyError(
        "CONFIG_ERROR",
        message,
        hint="修正 config/vocabulary.json 后重试",
        details={"errors": errors},
    )


def _normalize_groups(groups: list[dict[str, Any]], errors: list[dict[str, str]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    owner_by_tag: dict[str, str] = {}
    for group in groups:
        name = normalize_text(str(group["name"]))
        tags = normalize_tags([str(tag) for tag in group["tags"] if isinstance(tag, str)])
        if not name:
            errors.append(field_error("groups.name", "required", "分组名称不能为空", "填写分组名称"))
        for tag in tags:
            if tag in owner_by_tag:
                errors.append(
                    field_error("groups.tags", "duplicate", f"标签只能出现在一个分组：{tag}", "合并或移除重复分组标签")
                )
            else:
                owner_by_tag[tag] = name
        normalized.append({"name": name, "tags": tags})
    return normalized


def _normalize_aliases(raw: dict[str, Any], errors: list[dict[str, str]]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for raw_key, raw_value in raw.items():
        key = normalize_tag(str(raw_key))
        value = normalize_tag(str(raw_value))
        if not key or not value:
            errors.append(field_error("aliases", "required", "别名与目标词不能为空", "填写非空别名与规范词"))
            continue
        if key in aliases:
            errors.append(field_error("aliases", "duplicate", f"别名重复：{key}", "移除重复别名"))
        aliases[key] = value
    for key, value in aliases.items():
        if value in aliases:
            errors.append(field_error("aliases", "invalid", f"别名不得指向别名：{key} -> {value}", "使用单层别名映射"))
    return aliases


def validate_vocabulary_data(data: object) -> dict[str, Any]:
    """按 vocabulary.json Schema 与规则规范化词表；失败抛 CONFIG_ERROR。"""
    try:
        validate_schema("vocabulary.json", data)
    except CubbyError as exc:
        if exc.code == "INVALID_ARGUMENT":
            raise _vocabulary_error(
                list(exc.details.get("errors", [])) if isinstance(exc.details.get("errors"), list) else [],
                "词表字段校验失败",
            ) from exc
        raise
    if not isinstance(data, dict):
        raise _vocabulary_error([], "词表非法：顶层必须是对象")
    errors: list[dict[str, str]] = []
    groups = _normalize_groups(data["groups"] if isinstance(data["groups"], list) else [], errors)
    aliases = _normalize_aliases(data["aliases"] if isinstance(data["aliases"], dict) else {}, errors)
    forbidden = normalize_tags([str(item) for item in data["forbidden"] if isinstance(item, str)])
    if errors:
        raise _vocabulary_error(errors, "词表校验失败")
    return {"version": int(data["version"]), "groups": groups, "aliases": aliases, "forbidden": forbidden}


def load_vocabulary(home: Path) -> dict[str, Any]:
    """从运行根加载词表；文件缺失时返回空默认词表。"""
    path = vocabulary_path(home)
    if not path.is_file():
        return default_vocabulary()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CubbyError("CONFIG_ERROR", "词表文件无法读取或不是合法 JSON", hint="检查 config/vocabulary.json") from exc
    return validate_vocabulary_data(raw)
