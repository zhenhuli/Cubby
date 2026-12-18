"""字段规范化：文本、标签、关键词、属性键与原始文件名（docs/03 §2.3）。"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import TypeAlias

from cubby_library.validation.common import field_error

AttributeValue: TypeAlias = str | int | float | bool | None
_SPACE_RE = re.compile(r"[^\S\n]+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_MAX_FILENAME_LEN = 120


def normalize_text(value: str, *, multiline: bool = False) -> str:
    """NFKC、去首尾空白、折叠连续空白；multiline 时保留换行。"""
    text = unicodedata.normalize("NFKC", value)
    if not multiline:
        return re.sub(r"\s+", " ", text).strip()
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_SPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    return "\n".join(lines).strip()


def normalize_tag(value: str) -> str:
    """标签/关键词规范化：文本规范化后转小写。"""
    return normalize_text(value).lower()


def dedupe_preserve(values: Sequence[str]) -> list[str]:
    """去空并保序去重。"""
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def normalize_tags(values: Sequence[str]) -> list[str]:
    """规范化标签列表并保序去重。"""
    return dedupe_preserve([normalize_tag(value) for value in values])


def normalize_keywords(values: Sequence[str], tags: Sequence[str]) -> list[str]:
    """规范化补充关键词，并移除与 tags 重复的词（重复时保留在 tags）。"""
    normalized = normalize_tags(values)
    tag_set = set(tags)
    return [value for value in normalized if value not in tag_set]


def normalize_attributes(raw: Mapping[str, object]) -> tuple[dict[str, AttributeValue], list[dict[str, str]]]:
    """规范化扁平属性；值只允许 string/number/boolean/null，禁止嵌套。"""
    normalized: dict[str, AttributeValue] = {}
    errors: list[dict[str, str]] = []
    for raw_key, raw_value in raw.items():
        key = normalize_text(str(raw_key))
        if not key:
            errors.append(field_error("attributes", "required", "属性键不能为空", "使用非空字符串作为属性键"))
            continue
        field = f"attributes.{key}"
        if len(key) > 40:
            errors.append(field_error(field, "max_length", "属性键超过 40 字", "缩短属性键"))
            continue
        if isinstance(raw_value, (dict, list)):
            errors.append(field_error(field, "type", "属性值不能是对象或数组", "只允许字符串、数字、布尔或 null"))
            continue
        if raw_value is not None and not isinstance(raw_value, (str, int, float, bool)):
            errors.append(field_error(field, "type", "属性值类型不支持", "只允许字符串、数字、布尔或 null"))
            continue
        if isinstance(raw_value, float) and not math.isfinite(raw_value):
            errors.append(field_error(field, "range", "属性值必须是有限数字", "改用有限的数值或字符串"))
            continue
        normalized[key] = raw_value
    return normalized, errors


def sanitize_source_filename(file_name: str) -> str:
    """去路径与控制字符并截断到 120 字符，仅用作展示/建议保存名。"""
    text = unicodedata.normalize("NFKC", str(file_name))
    base = text.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = _CONTROL_RE.sub("", base).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return "file"
    return cleaned[:_MAX_FILENAME_LEN]
