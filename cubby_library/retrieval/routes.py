"""标签路与全文路召回及查询计划切词（docs/05 §3.1–3.2，D-098）。"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from cubby_library.retrieval.constants import KEYWORD_WEIGHT, ROUTE_K, TAG_WEIGHT
from cubby_library.storage.assets import AssetRow
from cubby_library.storage.search import token_fts_candidates
from cubby_library.storage.token_index import MEDIA_TYPE_ZH, attributes_search_text, term_weight, text_contains_term
from cubby_library.validation import dedupe_preserve, normalize_text

_TERM_SPLIT_RE = re.compile(r"[\s,，、。.;；:：!！?？'\"“”‘’（）()【】\[\]《》<>/\\|_-]+")
_CJK_PART_RE = re.compile(r"([\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+)")
_CJK_ONLY_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_CJK_BOUNDARY_CHARS = frozenset("的了着和与及或而把被就也都很更最又还再里")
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
    "只要",
)
_GENERIC_LEXICAL_TERMS = frozenset(
    {"视频", "素材", "画面", "片段", "镜头", "图片", "照片", "影像", "视频素材", "图", "片", "声音"}
)
_NEG_DE_RE = re.compile(r"(?:没有|无)([^，,。;；、\s的]{1,20}?)的")
_NEG_B_RE = re.compile(
    r"(?:不要|不含|不带|排除|去掉)([^，,。;；、]+?)"
    r"(?=\s|[，,。;；、]|但是|但|只要|不要|不含|不带|排除|去掉|没有|无|$)"
)
_MAX_QUERY_TERMS = 32
_MAX_PHRASE_TERM_LENGTH = 20
_MIN_LEXICON_TERM_LENGTH = 2
_SQL_IN_CHUNK = 400


@dataclass(frozen=True)
class QueryPlan:
    """非重叠正向词项、否定词项与完整短语补充词。"""

    terms: tuple[str, ...]
    neg_terms: tuple[str, ...]
    phrases: tuple[str, ...]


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
    """未登录词块：1–3 字整块保留（含 1 字词），更长按 2 字切、余 3 字整块。"""
    if not span:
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


def _phrase_from_chunk(chunk: str) -> str:
    stripped = chunk.strip("".join(sorted(_CJK_BOUNDARY_CHARS)))
    return stripped if 3 <= len(stripped) <= _MAX_PHRASE_TERM_LENGTH else ""


def _segment_cjk_run(run: str, lexicon: set[str], max_term_length: int) -> tuple[list[str], list[str]]:
    """返回 (非重叠词块, 完整短语补充)；短语只进 phrases 不进 terms。"""
    terms: list[str] = []
    phrases: list[str] = []
    for chunk in _strip_cjk_stop_terms(run):
        phrase = _phrase_from_chunk(chunk)
        if phrase:
            phrases.append(phrase)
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
    return terms, phrases


def _prepare_lexicon(lexicon: Iterable[str]) -> tuple[set[str], int]:
    folded: set[str] = set()
    for term in lexicon:
        stripped = term.strip().casefold()
        if _CJK_ONLY_RE.fullmatch(stripped) and len(stripped) >= _MIN_LEXICON_TERM_LENGTH:
            folded.add(stripped)
    return folded, max((len(term) for term in folded), default=0)


def _tokenize_part(part: str, lexicon: set[str], max_term_length: int) -> tuple[list[str], list[str]]:
    if not part:
        return [], []
    if _CJK_ONLY_RE.fullmatch(part):
        return _segment_cjk_run(part.casefold(), lexicon, max_term_length)
    if any(char.isalnum() for char in part):
        return [part.casefold()], []
    return [], []


def _tokenize_text(text: str, lexicon: set[str], max_term_length: int) -> tuple[list[str], list[str]]:
    terms: list[str] = []
    phrases: list[str] = []
    for chunk in _TERM_SPLIT_RE.split(text):
        for part in _CJK_PART_RE.split(chunk):
            part_terms, part_phrases = _tokenize_part(part, lexicon, max_term_length)
            terms.extend(part_terms)
            phrases.extend(part_phrases)
    return terms, phrases


def _extract_negations(normalized: str, lexicon: set[str], max_term_length: int) -> tuple[str, list[str]]:
    neg_raw: list[str] = []

    def collect_de(match: re.Match[str]) -> str:
        neg_raw.append(match.group(1))
        return " "

    def collect_b(match: re.Match[str]) -> str:
        neg_raw.append(match.group(1))
        return " "

    cleaned = _NEG_DE_RE.sub(collect_de, normalized)
    cleaned = _NEG_B_RE.sub(collect_b, cleaned)
    neg_terms: list[str] = []
    for span in neg_raw:
        span_terms, _ = _tokenize_text(span, lexicon, max_term_length)
        neg_terms.extend(span_terms)
    deduped_neg = dedupe_preserve(neg_terms)[:_MAX_QUERY_TERMS]
    return cleaned, deduped_neg


def parse_query_plan(query: str, lexicon: Iterable[str] = ()) -> QueryPlan:
    """解析查询计划：剥离否定区间与泛词分母，保留 1 字实词，词典最长匹配优先（D-098）。"""
    normalized = normalize_text(query)
    if not normalized:
        return QueryPlan((), (), ())
    folded_lexicon, max_term_length = _prepare_lexicon(lexicon)
    positive_text, neg_terms = _extract_negations(normalized, folded_lexicon, max_term_length)
    raw_terms, phrases = _tokenize_text(positive_text, folded_lexicon, max_term_length)
    neg_set = set(neg_terms)
    positive = [term for term in raw_terms if term.casefold() not in neg_set]
    specific = [term for term in positive if term not in _GENERIC_LEXICAL_TERMS]
    effective = specific or positive
    return QueryPlan(
        tuple(dedupe_preserve(effective)[:_MAX_QUERY_TERMS]),
        tuple(neg_terms),
        tuple(dedupe_preserve(phrases)[:_MAX_QUERY_TERMS]),
    )


def tokenize_query(query: str, lexicon: Iterable[str] = ()) -> list[str]:
    """兼容入口：返回正向非重叠切词 terms。"""
    return list(parse_query_plan(query, lexicon).terms)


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


def _source_filename(row: AssetRow) -> str:
    raw = row.technical.get("source_filename")
    return str(raw) if raw is not None else ""


def _row_fulltext_text(row: AssetRow, tags: Sequence[str]) -> str:
    parts = [
        row.caption,
        row.description,
        " ".join(tags),
        " ".join(row.extra_keywords),
        row.transcript,
        attributes_search_text(row.attributes),
        _source_filename(row),
        MEDIA_TYPE_ZH.get(row.media_type, ""),
    ]
    return " ".join(parts).casefold()


def fulltext_match_terms(row: AssetRow, tags: Sequence[str], terms: Sequence[str]) -> list[str]:
    """返回资产全文真正匹配到的查询词（中文子串、ASCII 词边界），仅用于命中解释。"""
    text = _row_fulltext_text(row, tags)
    return [term for term in terms if text_contains_term(text, term)]


def _pushdown_scope_sql(
    allowed_ids: set[str] | None,
    excluded_ids: set[str] | None,
    filter_sql: str | None,
    filter_params: Sequence[object],
) -> tuple[str | None, list[object]]:
    clauses: list[str] = [filter_sql] if filter_sql else []
    params: list[object] = list(filter_params)
    if filter_sql is None and allowed_ids is not None and len(allowed_ids) <= 900:
        ordered = sorted(allowed_ids)
        for start in range(0, len(ordered), _SQL_IN_CHUNK):
            chunk = ordered[start : start + _SQL_IN_CHUNK]
            clauses.append("assets.asset_id IN (" + ",".join("?" for _ in chunk) + ")")
            params.extend(chunk)
    if excluded_ids:
        ordered_excl = sorted(excluded_ids)
        for start in range(0, len(ordered_excl), _SQL_IN_CHUNK):
            chunk = ordered_excl[start : start + _SQL_IN_CHUNK]
            clauses.append("assets.asset_id NOT IN (" + ",".join("?" for _ in chunk) + ")")
            params.extend(chunk)
    combined = " AND ".join(f"({clause})" for clause in clauses) if clauses else None
    return combined, params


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
    """索引侧全文召回：单条 SQL 词项 MATCH + 硬过滤下推后全局 BM25 取 Top K，不装载资产行。"""
    if (allowed_ids is not None and not allowed_ids) or not terms or k <= 0:
        return FulltextRouteResult((), {}, {})
    scope_sql, scope_params = _pushdown_scope_sql(allowed_ids, excluded_ids, filter_sql, filter_params)
    rows = token_fts_candidates(conn, terms, k, filter_sql=scope_sql, filter_params=scope_params)
    ordered: list[str] = []
    bm25_raw: dict[str, float] = {}
    for asset_id, score in rows:
        if allowed_ids is not None and asset_id not in allowed_ids:
            continue
        if excluded_ids is not None and asset_id in excluded_ids:
            continue
        ordered.append(asset_id)
        bm25_raw[asset_id] = score
        if len(ordered) >= k:
            break
    return FulltextRouteResult(tuple(ordered), {}, bm25_raw)


def fulltext_route(
    conn: sqlite3.Connection,
    candidates: Sequence[AssetRow],
    tags_map: Mapping[str, list[str]],
    terms: Sequence[str],
    *,
    k: int = ROUTE_K,
) -> FulltextRouteResult:
    """内存候选全文召回：使用与覆盖率一致的词项匹配逻辑计算命中并按加权词数排序。"""
    del conn
    if not candidates or not terms or k <= 0:
        return FulltextRouteResult((), {}, {})
    scored: list[tuple[float, str, list[str]]] = []
    for row in candidates:
        matched = fulltext_match_terms(row, tags_map.get(row.asset_id, []), terms)
        if matched:
            score = sum(term_weight(term) for term in matched)
            scored.append((score, row.asset_id, matched))
    scored.sort(key=lambda item: (-item[0], item[1]))
    ranked = scored[:k]
    details = {asset_id: matched for _score, asset_id, matched in ranked}
    return FulltextRouteResult(tuple(item[1] for item in ranked), details, {})
