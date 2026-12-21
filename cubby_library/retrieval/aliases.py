"""词表别名的查询侧改写（D-092）。

只改写自由文本查询，不改写任何硬过滤参数，也不改写入库标签；
按最长别名优先、自左向右扫描，ASCII 别名要求词边界，避免命中英文单词内部。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from cubby_library.validation.normalize import normalize_tag, normalize_text


@dataclass(frozen=True)
class AliasRewrite:
    """一次查询改写的结果与生效的别名映射。"""

    query: str
    applied: dict[str, str]


def _boundary_ok(text: str, index: int, alias: str) -> bool:
    """ASCII 字母数字别名只允许整词匹配；中文别名按子串匹配。"""
    left_blocked = (
        alias[0].isascii()
        and alias[0].isalnum()
        and index > 0
        and text[index - 1].isascii()
        and text[index - 1].isalnum()
    )
    end = index + len(alias)
    right_blocked = (
        alias[-1].isascii() and alias[-1].isalnum() and end < len(text) and text[end].isascii() and text[end].isalnum()
    )
    return not (left_blocked or right_blocked)


def _normalized_pairs(aliases: Mapping[str, str]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw_alias, raw_canonical in aliases.items():
        alias = normalize_tag(str(raw_alias))
        canonical = normalize_tag(str(raw_canonical))
        if not alias or not canonical or alias == canonical or alias in seen:
            continue
        seen.add(alias)
        pairs.append((alias, canonical))
    pairs.sort(key=lambda pair: (-len(pair[0]), pair[0]))
    return pairs


def apply_vocabulary_aliases(query: str, aliases: Mapping[str, str]) -> AliasRewrite:
    """把查询中的别名按词表单层映射改写为规范词。

    - 保持原查询中未命中别名的字符大小写与空白；
    - 已替换出来的规范词不会被再次扫描，保证单层映射；
    - 词表为空、非法或未命中时返回原查询。
    """
    normalized = normalize_text(query)
    pairs = _normalized_pairs(aliases) if normalized and aliases else []
    if not pairs:
        return AliasRewrite(query=normalized, applied={})
    scan = normalized.lower()
    out: list[str] = []
    applied: dict[str, str] = {}
    index = 0
    size = len(scan)
    while index < size:
        matched = False
        for alias, canonical in pairs:
            if scan.startswith(alias, index) and _boundary_ok(scan, index, alias):
                out.append(canonical)
                applied[alias] = canonical
                index += len(alias)
                matched = True
                break
        if not matched:
            out.append(normalized[index])
            index += 1
    return AliasRewrite(query=normalize_text("".join(out)), applied=applied)
