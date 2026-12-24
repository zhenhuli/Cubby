"""词表别名的查询侧加法扩展（D-102，取代 D-092 的破坏性字符串替换）。

只扩展自由文本查询的补充规范词，保留原查询不变，不改写任何硬过滤参数，也不改写入库标签；
按最长别名优先、自左向右单层扫描，ASCII 别名要求词边界，避免命中英文单词内部。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from cubby_library.validation.normalize import normalize_tag, normalize_text


@dataclass(frozen=True)
class AliasExpansion:
    """一次别名加法扩展结果：query 为原规范化查询，canonical_variants 为补充规范词。"""

    query: str
    canonical_variants: tuple[str, ...]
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


def expand_vocabulary_aliases(query: str, aliases: Mapping[str, str]) -> AliasExpansion:
    """保留原规范化查询，把命中的规范词按首次命中顺序作为补充变体返回（单层不二次扫描）。"""
    normalized = normalize_text(query)
    pairs = _normalized_pairs(aliases) if normalized and aliases else []
    if not pairs:
        return AliasExpansion(query=normalized, canonical_variants=(), applied={})
    scan = normalized.lower()
    applied: dict[str, str] = {}
    canonicals: list[str] = []
    index = 0
    size = len(scan)
    while index < size:
        for alias, canonical in pairs:
            if scan.startswith(alias, index) and _boundary_ok(scan, index, alias):
                applied.setdefault(alias, canonical)
                canonicals.append(canonical)
                index += len(alias)
                break
        else:
            index += 1
    ordered_canonicals = tuple(dict.fromkeys(item for item in canonicals if item != normalized))
    return AliasExpansion(query=normalized, canonical_variants=ordered_canonicals, applied=applied)
