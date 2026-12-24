"""检索索引与查询共用的纯文本分词、属性/文件名/分类索引文本与 FTS 表达式构造（无 SQL，docs/05 §3，D-098）。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

_CJK_SEGMENT_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_SEGMENT_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+|[A-Za-z0-9]+")
_ASCII_ALNUM_RE = re.compile(r"[A-Za-z0-9]+")
_FILENAME_PART_SPLIT_RE = re.compile(r"[_\-\s\.（）()【】\[\]、，,]+")

CATEGORY_ZH: dict[str, str] = {
    "clip": "视频片段",
    "raw": "原始素材",
    "bgm": "背景音乐",
    "voice": "语音",
    "sfx": "音效",
}
MEDIA_TYPE_ZH: dict[str, str] = {
    "image": "图片 图像",
    "video": "视频",
    "audio": "音频",
}


def term_weight(term: str) -> float:
    """词项权重：1 字词 0.5，≥2 字词 1.0；供标签 SQL 与词法覆盖率统一加权。"""
    return 0.5 if len(term.strip()) == 1 else 1.0


def is_ascii_word(term: str) -> bool:
    """判断是否为纯 ASCII 字母数字词项（覆盖匹配按词边界而非子串）。"""
    text = term.strip()
    return bool(text) and bool(_ASCII_ALNUM_RE.fullmatch(text))


def word_boundary_pattern(term: str) -> re.Pattern[str]:
    """英文/数字词的整词边界正则（避免 cat 误匹配 category）。"""
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term.strip().casefold()) + r"(?![A-Za-z0-9])")


def text_contains_term(text_casefolded: str, term: str) -> bool:
    """中文按子串匹配、ASCII 词按词边界匹配（输入文本需已 casefold）。"""
    clean = term.strip().casefold()
    if not clean:
        return False
    if is_ascii_word(clean):
        return bool(word_boundary_pattern(clean).search(text_casefolded))
    return clean in text_casefolded


def attributes_search_text(attributes: Mapping[str, Any]) -> str:
    """属性检索文本：含属性键；布尔值写入“键 有/无 有键/无键”双语义。"""
    parts: list[str] = []
    for key in sorted(attributes, key=str):
        value = attributes[key]
        if value is None:
            continue
        name = str(key).strip()
        if not name:
            continue
        if isinstance(value, bool):
            if value:
                parts.append(f"{name} 有 有{name}")
            else:
                parts.append(f"{name} 无 无{name}")
        else:
            parts.append(f"{name} {value}")
    return " ".join(parts)


def filename_search_parts(source_filename: str) -> str:
    """原文件名检索文本：完整文件名、去扩展名 stem 与分隔片段拼接。"""
    name = (source_filename or "").strip()
    if not name:
        return ""
    stem = Path(name).stem
    parts = [name, stem]
    for piece in _FILENAME_PART_SPLIT_RE.split(stem):
        piece = piece.strip()
        if piece and piece not in parts:
            parts.append(piece)
    return " ".join(parts)


def category_search_terms(media_type: str, category: str) -> str:
    """媒体类型与分类中文通用词（只写索引列，不改资产字段）。"""
    parts = [MEDIA_TYPE_ZH.get(media_type, "")]
    if category and category in CATEGORY_ZH:
        parts.append(CATEGORY_ZH[category])
    return " ".join(part for part in parts if part)


def index_tokens(text: str, *, include_single_char: bool) -> str:
    """生成 FTS 列 token 串：单字与 ASCII 整词同字段去重，中文重叠二字按片段连续写入保短语连续（D-099）。"""
    tokens: list[str] = []
    seen_words: set[str] = set()
    for segment in _SEGMENT_RE.findall(text.casefold()):
        if _CJK_SEGMENT_RE.fullmatch(segment):
            if include_single_char:
                new_singles = [ch for ch in segment if ch not in seen_words]
                tokens.extend(new_singles)
                seen_words.update(new_singles)
            tokens.extend(segment[index : index + 2] for index in range(len(segment) - 1))
        elif segment and segment not in seen_words:
            seen_words.add(segment)
            tokens.append(segment)
    return " ".join(tokens)


def build_token_columns(
    *,
    caption: str,
    tags: Sequence[str],
    extra_keywords: Sequence[str],
    description: str,
    source_filename: str,
    media_type: str,
    category: str,
    attributes: Mapping[str, Any],
    transcript: str,
) -> tuple[str, str, str, str, str, str, str, str]:
    """按 assets_token_fts 的 8 个内容列顺序构造 token 串。"""
    return (
        index_tokens(caption, include_single_char=True),
        index_tokens(" ".join(tags), include_single_char=True),
        index_tokens(" ".join(extra_keywords), include_single_char=True),
        index_tokens(description, include_single_char=False),
        index_tokens(filename_search_parts(source_filename), include_single_char=True),
        index_tokens(category_search_terms(media_type, category), include_single_char=False),
        index_tokens(attributes_search_text(attributes), include_single_char=False),
        index_tokens(transcript, include_single_char=False),
    )


def _cjk_fts_subquery(term: str) -> str:
    if len(term) == 1:
        return f'"{term}"'
    bigrams = " ".join(term[index : index + 2] for index in range(len(term) - 1))
    return f'"{bigrams}"'


def _segment_fts_subquery(segment: str) -> str:
    if _CJK_SEGMENT_RE.fullmatch(segment):
        return _cjk_fts_subquery(segment)
    if _ASCII_ALNUM_RE.fullmatch(segment):
        escaped = segment.replace('"', "")
        return f'"{escaped}"*' if len(escaped) >= 2 else f'"{escaped}"'
    return ""


def _term_fts_clause(term: str) -> str:
    sub_exprs = [sub for seg in _SEGMENT_RE.findall(term) if (sub := _segment_fts_subquery(seg))]
    if not sub_exprs:
        return ""
    return "(" + " AND ".join(sub_exprs) + ")" if len(sub_exprs) > 1 else sub_exprs[0]


def fts_match_expr(terms: Sequence[str]) -> str:
    """把非空查询词项列表转成 FTS5 OR 表达式；无法构造的项忽略，全空返回空串。"""
    clauses = [clause for raw in terms if (clause := _term_fts_clause(str(raw).strip().casefold()))]
    return " OR ".join(clauses)
