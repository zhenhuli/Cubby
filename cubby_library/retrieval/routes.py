"""标签路与全文路召回（docs/05 §3.1–3.2）。"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from cubby_library.retrieval.constants import KEYWORD_WEIGHT, ROUTE_K, TAG_WEIGHT
from cubby_library.storage.assets import AssetRow
from cubby_library.storage.search import fts_long_candidates, fts_short_candidates
from cubby_library.validation import dedupe_preserve, normalize_text

_TERM_SPLIT_RE = re.compile(r"[\s,，、;；]+")
_CJK_PART_RE = re.compile(r"([\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+)")
_CJK_ONLY_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_CJK_BOUNDARY_CHARS = frozenset("的了着和与及或而把被就也都很更最又还再")
_CJK_STOP_TERMS = (
    "适合做",
    "适合",
    "配的",
    "关于",
    "用于",
    "用来",
    "可以",
    "需要",
    "想要",
    "帮我",
    "给我",
    "找一下",
    "推荐",
    "一个",
    "一些",
    "什么",
    "怎么",
    "如何",
    "或者",
    "以及",
    "还是",
    "还有",
    "比较",
    "非常",
    "最好",
)
_MAX_QUERY_TERMS = 32
_MAX_PHRASE_TERM_LENGTH = 20
_MIN_LEXICON_TERM_LENGTH = 2


@dataclass(frozen=True)
class TagRouteResult:
    ids: tuple[str, ...]
    details: dict[str, tuple[list[str], list[str]]]


@dataclass(frozen=True)
class FulltextRouteResult:
    ids: tuple[str, ...]
    details: dict[str, list[str]]
    bm25_raw: dict[str, float]


def _fallback_cjk_terms(span: str) -> list[str]:
    """未登录词按 2 字非重叠切块，余 3 字保留为一块；单字虚词丢弃。"""
    if len(span) < 2:
        return []
    if len(span) <= 3:
        return [span]
    terms: list[str] = []
    index = 0
    while len(span) - index > 3:
        terms.append(span[index : index + 2])
        index += 2
    terms.append(span[index:])
    return terms


def _strip_cjk_stop_terms(run: str) -> list[str]:
    for stop in _CJK_STOP_TERMS:
        run = run.replace(stop, " ")
    return [part for part in run.split(" ") if part]


def _longest_lexicon_match(chunk: str, index: int, max_term_length: int, lexicon: set[str]) -> str | None:
    upper = min(len(chunk), index + max_term_length)
    for end in range(upper, index + 1, -1):
        candidate = chunk[index:end]
        if candidate in lexicon:
            return candidate
    return None


def _segment_cjk_run(run: str, lexicon: set[str], max_term_length: int) -> list[str]:
    """词典最长匹配切词；未命中片段用稳定的二字块兜底，避免整句只成一个词。"""
    terms: list[str] = []
    if 3 <= len(run) <= _MAX_PHRASE_TERM_LENGTH:
        terms.append(run)
    for chunk in _strip_cjk_stop_terms(run):
        pending: list[str] = []
        index = 0
        while index < len(chunk):
            matched = _longest_lexicon_match(chunk, index, max_term_length, lexicon)
            if matched is not None:
                terms.extend(_fallback_cjk_terms("".join(pending)))
                pending = []
                terms.append(matched)
                index += len(matched)
                continue
            char = chunk[index]
            if char in _CJK_BOUNDARY_CHARS:
                terms.extend(_fallback_cjk_terms("".join(pending)))
                pending = []
            else:
                pending.append(char)
            index += 1
        terms.extend(_fallback_cjk_terms("".join(pending)))
    return terms


def _prepare_lexicon(lexicon: Iterable[str]) -> tuple[set[str], int]:
    folded: set[str] = set()
    for term in lexicon:
        stripped = term.strip()
        if _CJK_ONLY_RE.fullmatch(stripped) and len(stripped) >= _MIN_LEXICON_TERM_LENGTH:
            folded.add(stripped.casefold())
    return folded, max((len(term) for term in folded), default=0)


def _tokenize_chunk(chunk: str, lexicon: set[str], max_term_length: int) -> list[str]:
    terms: list[str] = []
    for part in _CJK_PART_RE.split(chunk):
        if not part:
            continue
        if _CJK_ONLY_RE.fullmatch(part):
            terms.extend(_segment_cjk_run(part.casefold(), lexicon, max_term_length))
        elif any(char.isalnum() for char in part):
            terms.append(part)
    return terms


def tokenize_query(query: str, lexicon: Iterable[str] = ()) -> list[str]:
    """规范化查询并切词：英文/数字按空白标点切分，中文优先按素材词项最长匹配，未登录片段按块兜底。"""
    normalized = normalize_text(query)
    if not normalized:
        return []
    folded_lexicon, max_term_length = _prepare_lexicon(lexicon)
    result: list[str] = []
    for chunk in _TERM_SPLIT_RE.split(normalized):
        if chunk:
            result.extend(_tokenize_chunk(chunk, folded_lexicon, max_term_length))
    return dedupe_preserve(result)[:_MAX_QUERY_TERMS]


def _tag_match(
    tags: Sequence[str],
    keywords: Sequence[str],
    query_norm: str,
    terms: Sequence[str],
) -> tuple[list[str], list[str], float]:
    folded_query = query_norm.casefold()
    folded_terms = [term.casefold() for term in terms]

    def matches(value: str) -> bool:
        folded = value.casefold()
        return bool(folded) and (
            folded in folded_query or any(term == folded or term in folded or folded in term for term in folded_terms)
        )

    matched_tags = [tag for tag in tags if matches(tag)]
    matched_keywords = [keyword for keyword in keywords if matches(keyword)]
    if not matched_tags and not matched_keywords:
        return [], [], 0.0
    weight = len(matched_tags) * TAG_WEIGHT + len(matched_keywords) * KEYWORD_WEIGHT
    return matched_tags, matched_keywords, weight / max(1, len(terms))


def tag_route_raw(
    candidates: Sequence[tuple[str, Sequence[str]]],
    tags_map: Mapping[str, list[str]],
    query_norm: str,
    terms: Sequence[str],
    *,
    k: int = ROUTE_K,
) -> TagRouteResult:
    """标签路：候选为 (asset_id, extra_keywords) 轻量列表，避免装载全字段。"""
    if not terms:
        return TagRouteResult((), {})
    scored: list[tuple[float, str, list[str], list[str]]] = []
    for asset_id, extra_keywords in candidates:
        matched_tags, matched_kw, score = _tag_match(tags_map.get(asset_id, []), extra_keywords, query_norm, terms)
        if matched_tags or matched_kw:
            scored.append((score, asset_id, matched_tags, matched_kw))
    scored.sort(key=lambda item: (-item[0], item[1]))
    ranked = scored[:k]
    details = {asset_id: (tags, keywords) for _, asset_id, tags, keywords in ranked}
    return TagRouteResult(tuple(item[1] for item in ranked), details)


def tag_route(
    candidates: Sequence[AssetRow],
    tags_map: Mapping[str, list[str]],
    query_norm: str,
    terms: Sequence[str],
    *,
    k: int = ROUTE_K,
) -> TagRouteResult:
    pairs = [(row.asset_id, row.extra_keywords) for row in candidates]
    return tag_route_raw(pairs, tags_map, query_norm, terms, k=k)


def tag_match_details(
    tags: Sequence[str],
    keywords: Sequence[str],
    query_norm: str,
    terms: Sequence[str],
) -> tuple[list[str], list[str]]:
    """返回单个资产命中的标签与补充关键词（仅用于最终分页项的命中解释）。"""
    matched_tags, matched_keywords, _score = _tag_match(tags, keywords, query_norm, terms)
    return matched_tags, matched_keywords


def _row_fulltext_text(row: AssetRow, tags: Sequence[str]) -> str:
    parts = [
        row.caption,
        row.description,
        " ".join(tags),
        " ".join(row.extra_keywords),
        row.transcript,
        " ".join(str(value) for value in row.attributes.values() if value is not None),
    ]
    return " ".join(parts).lower()


def fulltext_match_terms(row: AssetRow, tags: Sequence[str], terms: Sequence[str]) -> list[str]:
    """返回资产全文匹配到的查询词，仅用于最终分页项的命中解释。"""
    text = _row_fulltext_text(row, tags)
    return [term for term in terms if term.lower() in text]


def _fulltext_candidates(
    conn: sqlite3.Connection,
    allowed_ids: set[str] | None,
    terms: Sequence[str],
    k: int,
    *,
    excluded_ids: set[str] | None = None,
    filter_sql: str | None = None,
    filter_params: Sequence[object] = (),
) -> tuple[list[str], dict[str, float]]:
    if allowed_ids is not None and not allowed_ids:
        return [], {}
    long_terms = [term for term in terms if len(term) >= 3]
    short_terms = [term for term in terms if len(term) < 3]
    ordered: list[str] = []
    bm25_raw: dict[str, float] = {}

    def allowed(asset_id: str) -> bool:
        return (allowed_ids is None or asset_id in allowed_ids) and (
            excluded_ids is None or asset_id not in excluded_ids
        )

    if long_terms:
        long_rows = fts_long_candidates(conn, long_terms, k, filter_sql=filter_sql, filter_params=filter_params)
        for asset_id, raw in long_rows:
            if allowed(asset_id):
                ordered.append(asset_id)
                bm25_raw[asset_id] = raw
    for term in short_terms:
        short_ids = fts_short_candidates(conn, term, k, filter_sql=filter_sql, filter_params=filter_params)
        for asset_id in short_ids:
            if allowed(asset_id):
                ordered.append(asset_id)
    return dedupe_preserve(ordered), bm25_raw


def _rank_fulltext(
    conn: sqlite3.Connection,
    allowed_ids: set[str] | None,
    terms: Sequence[str],
    load_bundle: Callable[[list[str]], tuple[Mapping[str, AssetRow], Mapping[str, list[str]]]],
    k: int,
    *,
    excluded_ids: set[str] | None = None,
) -> FulltextRouteResult:
    if (allowed_ids is not None and not allowed_ids) or not terms:
        return FulltextRouteResult((), {}, {})
    ordered, bm25_raw = _fulltext_candidates(conn, allowed_ids, terms, k, excluded_ids=excluded_ids)
    rows_map, tags_map = load_bundle(ordered)
    details: dict[str, list[str]] = {}
    ranked: list[str] = []
    for asset_id in ordered:
        row = rows_map.get(asset_id)
        if row is None:
            continue
        matched = fulltext_match_terms(row, tags_map.get(asset_id, []), terms)
        if not matched:
            continue
        details[asset_id] = matched
        ranked.append(asset_id)
        if len(ranked) >= k:
            break
    return FulltextRouteResult(tuple(ranked), {asset_id: details[asset_id] for asset_id in ranked}, bm25_raw)


def fulltext_route_index(
    conn: sqlite3.Connection,
    allowed_ids: set[str] | None,
    terms: Sequence[str],
    *,
    excluded_ids: set[str] | None = None,
    filter_sql: str | None = None,
    filter_params: Sequence[object] = (),
    k: int = ROUTE_K,
) -> FulltextRouteResult:
    """索引侧全文召回：不装载候选资产行/标签，命中词与明细留到分页项构建时计算。"""
    if (allowed_ids is not None and not allowed_ids) or not terms:
        return FulltextRouteResult((), {}, {})
    ordered, bm25_raw = _fulltext_candidates(
        conn,
        allowed_ids,
        terms,
        k,
        excluded_ids=excluded_ids,
        filter_sql=filter_sql,
        filter_params=filter_params,
    )
    return FulltextRouteResult(tuple(ordered[:k]), {}, bm25_raw)


def fulltext_route(
    conn: sqlite3.Connection,
    candidates: Sequence[AssetRow],
    tags_map: Mapping[str, list[str]],
    terms: Sequence[str],
    *,
    k: int = ROUTE_K,
) -> FulltextRouteResult:
    """长词走 FTS5 BM25，短词走 LIKE 降级并按候选过滤合并。"""
    if not candidates or not terms:
        return FulltextRouteResult((), {}, {})
    allowed = {row.asset_id: row for row in candidates}

    def bundle(ids: list[str]) -> tuple[Mapping[str, AssetRow], Mapping[str, list[str]]]:
        subset = {asset_id: allowed[asset_id] for asset_id in ids if asset_id in allowed}
        return subset, tags_map

    return _rank_fulltext(conn, set(allowed), terms, bundle, k)
