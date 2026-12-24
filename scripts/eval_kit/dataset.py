"""评测数据集与报告的数据结构及 JSONL 读写（docs/05 §2）。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DIFFICULTIES: tuple[str, ...] = ("easy", "medium", "hard", "negative")
MEDIA_GROUPS: tuple[str, ...] = ("image", "video", "audio", "mixed", "negative")
REVIEW_STATUSES: tuple[str, ...] = ("confirmed", "draft")
SOURCES: tuple[str, ...] = ("fixture", "usage", "failure", "variant", "manual", "filename")


class DatasetError(ValueError):
    """评测集格式错误：带文件名与行号，便于修正数据本身。"""


@dataclass(frozen=True)
class QueryCase:
    case_id: str
    query: str
    difficulty: str
    media: str
    source: str
    review_status: str
    filters: dict[str, Any]
    must_hit: tuple[str, ...]
    should_hit: tuple[str, ...]
    must_not: tuple[str, ...]
    zero_hit: bool
    library_signature: str = ""
    judged_pool: tuple[str, ...] = ()
    relevance_grades: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class FilterCase:
    case_id: str
    query: str
    filters: dict[str, Any]
    expect: dict[str, Any]
    review_status: str
    source: str


@dataclass(frozen=True)
class TaggingCase:
    case_id: str
    asset_ref: str
    media_type: str
    review_status: str
    source: str
    gold: dict[str, Any]


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise DatasetError(f"无法读取文件：{path}（{exc}）") from exc
    except json.JSONDecodeError as exc:
        raise DatasetError(f"JSON 解析失败：{path}：{exc}") from exc


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise DatasetError(f"无法读取文件：{path}（{exc}）") from exc
    rows: list[dict[str, Any]] = []
    for lineno, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{path.name}:{lineno} JSON 解析失败：{exc}") from exc
        if not isinstance(data, dict):
            raise DatasetError(f"{path.name}:{lineno} 每行必须是 JSON 对象")
        rows.append(data)
    return rows


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8")


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _str_tuple(raw: Any, label: str, line_label: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise DatasetError(f"{line_label} 的 {label} 必须是字符串数组")
    return tuple(item.strip() for item in raw if item.strip())


def _str_field(row: dict[str, Any], name: str, line_label: str, *, default: str | None = None) -> str:
    raw = row.get(name)
    if raw is None and default is not None:
        return default
    if not isinstance(raw, str) or not raw.strip():
        raise DatasetError(f"{line_label} 缺少非空字段 {name}")
    return raw.strip()


def _dict_field(row: dict[str, Any], name: str, line_label: str) -> dict[str, Any]:
    raw = row.get(name, {})
    if not isinstance(raw, dict):
        raise DatasetError(f"{line_label} 的 {name} 必须是对象")
    return dict(raw)


def _check_enum(value: str, allowed: tuple[str, ...], label: str, line_label: str) -> None:
    if value not in allowed:
        raise DatasetError(f"{line_label} 的 {label} 非法：{value}（可选：{', '.join(allowed)}）")


def _relevance_grades(raw: Any, label: str) -> tuple[tuple[str, int], ...]:
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise DatasetError(f"{label} 的 relevance_grades 必须是对象（引用 → 0/1/2）")
    pairs: list[tuple[str, int]] = []
    for key, value in raw.items():
        name = str(key).strip()
        if not name or isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1, 2):
            raise DatasetError(f"{label} 的 relevance_grades 键必须为非空引用，值只能为 0/1/2：{key!r}={value!r}")
        pairs.append((name, value))
    return tuple(sorted(pairs))


def _optional_str_field(row: dict[str, Any], name: str, label: str) -> str:
    raw = row.get(name)
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise DatasetError(f"{label} 的 {name} 必须是字符串")
    return raw.strip()


def load_query_cases(path: Path) -> list[QueryCase]:
    cases: list[QueryCase] = []
    for index, row in enumerate(read_jsonl(path), 1):
        label = f"{path.name}:{index}"
        expected = _dict_field(row, "expected", label)
        difficulty = _str_field(row, "difficulty", label, default="medium")
        media = _str_field(row, "media", label, default="mixed")
        _check_enum(difficulty, DIFFICULTIES, "difficulty", label)
        _check_enum(media, MEDIA_GROUPS, "media", label)
        review_status = _str_field(row, "review_status", label, default="confirmed")
        _check_enum(review_status, REVIEW_STATUSES, "review_status", label)
        source = _str_field(row, "source", label, default="manual")
        _check_enum(source, SOURCES, "source", label)
        cases.append(
            QueryCase(
                case_id=_str_field(row, "case_id", label),
                query=_str_field(row, "query", label),
                difficulty=difficulty,
                media=media,
                source=source,
                review_status=review_status,
                filters=_dict_field(row, "filters", label),
                must_hit=_str_tuple(expected.get("must_hit"), "must_hit", label),
                should_hit=_str_tuple(expected.get("should_hit"), "should_hit", label),
                must_not=_str_tuple(expected.get("must_not"), "must_not", label),
                zero_hit=bool(expected.get("zero_hit", False)),
                library_signature=_optional_str_field(row, "library_signature", label),
                judged_pool=_str_tuple(expected.get("judged_pool"), "judged_pool", label),
                relevance_grades=_relevance_grades(expected.get("relevance_grades"), label),
            )
        )
    return cases


def load_filter_cases(path: Path) -> list[FilterCase]:
    cases: list[FilterCase] = []
    for index, row in enumerate(read_jsonl(path), 1):
        label = f"{path.name}:{index}"
        review_status = _str_field(row, "review_status", label, default="confirmed")
        _check_enum(review_status, REVIEW_STATUSES, "review_status", label)
        source = _str_field(row, "source", label, default="manual")
        _check_enum(source, SOURCES, "source", label)
        query = row.get("query", "")
        if not isinstance(query, str):
            raise DatasetError(f"{label} 的 query 必须是字符串")
        cases.append(
            FilterCase(
                case_id=_str_field(row, "case_id", label),
                query=query.strip(),
                filters=_dict_field(row, "filters", label),
                expect=_dict_field(row, "expect", label),
                review_status=review_status,
                source=source,
            )
        )
    return cases


def load_tagging_cases(path: Path) -> list[TaggingCase]:
    cases: list[TaggingCase] = []
    for index, row in enumerate(read_jsonl(path), 1):
        label = f"{path.name}:{index}"
        review_status = _str_field(row, "review_status", label, default="confirmed")
        _check_enum(review_status, REVIEW_STATUSES, "review_status", label)
        source = _str_field(row, "source", label, default="manual")
        _check_enum(source, SOURCES, "source", label)
        gold = _dict_field(row, "gold", label)
        if not isinstance(gold.get("tags"), list) or not gold["tags"]:
            raise DatasetError(f"{label} 的 gold.tags 必须是非空数组")
        if review_status == "confirmed" and gold.get("derived_from") == "current_metadata":
            raise DatasetError(
                f"{label} 的 gold.derived_from=current_metadata 只是当前元数据快照，"
                "只能作为 draft 保存，标为 confirmed 会构成自己比自己的恒等假指标"
            )
        cases.append(
            TaggingCase(
                case_id=_str_field(row, "case_id", label),
                asset_ref=str(row.get("asset_ref") or "").strip(),
                media_type=_str_field(row, "media_type", label, default="image"),
                review_status=review_status,
                source=source,
                gold=gold,
            )
        )
    return cases
