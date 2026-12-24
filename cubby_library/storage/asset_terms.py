"""资产标签/关键词词项索引匹配与 SQL 聚合（docs/05 §3.1，D-098）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from cubby_library.storage.assets import _storage_error, candidate_filter_sql
from cubby_library.storage.token_index import is_ascii_word, term_weight

_MAX_TERMS = 32
_IN_CHUNK = 400


def load_query_lexicon(conn: sqlite3.Connection, query_norm: str) -> tuple[str, ...]:
    """读取出现在查询中的素材词项（标签/补充关键词），供查询切词最长匹配使用。"""
    if not query_norm:
        return ()
    try:
        rows = conn.execute(
            "SELECT DISTINCT term FROM asset_terms WHERE length(term) >= 2 AND instr(?, term) > 0",
            (query_norm,),
        ).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("查询词项读取失败") from exc
    return tuple(str(row["term"]) for row in rows)


def _term_condition(term: str) -> tuple[str, list[str]]:
    """单个词项在 asset_terms.term 上的匹配条件：纯 ASCII 精确等值，中文等值或子串包含。"""
    if is_ascii_word(term):
        return "t.term = ?", [term]
    return "(t.term = ? OR instr(t.term, ?) > 0)", [term, term]


def _exists_clause(kind: str, cond: str) -> str:
    return (
        f"EXISTS (SELECT 1 FROM asset_terms AS t WHERE t.asset_id = assets.asset_id AND t.kind = '{kind}' AND {cond})"
    )


def _score_expression(
    query_norm: str,
    terms: Sequence[str],
    tag_weight: float,
    keyword_weight: float,
) -> tuple[str, list[object]]:
    parts: list[str] = []
    params: list[object] = []
    seen: set[str] = set()
    for raw in terms:
        term = str(raw).strip().casefold()
        if not term or term in seen:
            continue
        seen.add(term)
        cond, cond_params = _term_condition(term)
        weight = term_weight(term)
        parts.append(f"(? * {_exists_clause('tag', cond)} + ? * {_exists_clause('keyword', cond)})")
        params.extend([tag_weight * weight, *cond_params, keyword_weight * weight, *cond_params])
        if len(seen) >= _MAX_TERMS:
            break
    clean_query = query_norm.strip().casefold()
    if clean_query:
        parts.append(f"(? * {_exists_clause('tag', 't.term = ?')})")
        params.extend([tag_weight, clean_query])
    return (" + ".join(parts) if parts else "0"), params


def _not_in_clauses(exclude_asset_ids: Sequence[str]) -> tuple[str, list[object]]:
    unique = list(dict.fromkeys(str(item) for item in exclude_asset_ids if item))
    clauses: list[str] = []
    params: list[object] = []
    for start in range(0, len(unique), _IN_CHUNK):
        chunk = unique[start : start + _IN_CHUNK]
        placeholders = ",".join("?" for _ in chunk)
        clauses.append(f"assets.asset_id NOT IN ({placeholders})")
        params.extend(chunk)
    return "".join(f" AND {clause}" for clause in clauses), params


def rank_tag_matches(
    conn: sqlite3.Connection,
    *,
    status: str,
    media_type: str | None = None,
    category: str | None = None,
    owner: str | None = None,
    batch_id: str | None = None,
    include_tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    duration_min: float | None = None,
    duration_max: float | None = None,
    query_norm: str,
    terms: list[str],
    tag_weight: float,
    keyword_weight: float,
    k: int,
    exclude_asset_ids: list[str] | None = None,
) -> list[tuple[str, float]]:
    """按查询词去重 EXISTS 加权计标签/关键词分：每词每资产最多计一次，SQL 内排序取 Top K。"""
    if k <= 0:
        return []
    score_sql, score_params = _score_expression(query_norm, terms, tag_weight, keyword_weight)
    if score_sql == "0":
        return []
    where_sql, filter_params = candidate_filter_sql(
        status=status,
        media_type=media_type,
        category=category,
        owner=owner,
        batch_id=batch_id,
        include_tags=include_tags,
        exclude_tags=exclude_tags,
        duration_min=duration_min,
        duration_max=duration_max,
    )
    excl_sql, excl_params = _not_in_clauses(exclude_asset_ids or [])
    sql = (
        f"SELECT asset_id, score FROM ("
        f"SELECT assets.asset_id AS asset_id, ({score_sql}) AS score FROM assets "
        f"WHERE {where_sql}{excl_sql}"
        f") WHERE score > 0 ORDER BY score DESC, asset_id ASC LIMIT ?"
    )
    sql_params: list[object] = [*score_params, *filter_params, *excl_params, k]
    try:
        rows = conn.execute(sql, sql_params).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("检索候选匹配失败") from exc
    return [(str(row["asset_id"]), float(row["score"])) for row in rows]
