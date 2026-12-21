"""资产标签/关键词词项索引匹配与 SQL 聚合（docs/05 §3.1）。"""

from __future__ import annotations

import sqlite3

from cubby_library.storage.assets import _storage_error, candidate_filter_sql

_MAX_SUBSTRING_QUERY_LENGTH = 20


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


def _query_substrings(query_norm: str) -> list[str]:
    """枚举查询的非空子串，用于命中 `instr(query_norm, term) > 0` 的索引查询。"""
    if not query_norm or len(query_norm) > _MAX_SUBSTRING_QUERY_LENGTH:
        return []
    seen: set[str] = set()
    substrings: list[str] = []
    for start in range(len(query_norm)):
        for end in range(start + 1, len(query_norm) + 1):
            part = query_norm[start:end]
            if part not in seen:
                seen.add(part)
                substrings.append(part)
    return substrings


def _term_match_clause(column: str, query_norm: str, terms: list[str]) -> tuple[str, list[str]]:
    parts: list[str] = []
    params: list[str] = []
    substrings = _query_substrings(query_norm)
    if substrings:
        placeholders = ",".join("?" for _ in substrings)
        parts.append(f"{column} IN ({placeholders})")
        params.extend(substrings)
    elif query_norm:
        parts.append(f"instr(?, {column}) > 0")
        params.append(query_norm)
    for term in terms:
        parts.append(f"({column} = ? OR instr({column}, ?) > 0)")
        params.extend([term, term])
    return ("(" + " OR ".join(parts) + ")") if parts else "0", params


def _rank_tag_sql(where: str, match_cond: str) -> str:
    return (
        "SELECT t.asset_id AS asset_id, SUM(CASE t.kind WHEN 'tag' THEN ? ELSE ? END) AS score "
        "FROM asset_terms AS t JOIN assets ON assets.asset_id = t.asset_id "
        f"WHERE {where} AND {match_cond} "
        "GROUP BY t.asset_id ORDER BY score DESC, t.asset_id ASC LIMIT ?"
    )


def _rank_terms_sql(match_cond: str, excluded_count: int) -> str:
    exclusion = (
        " AND t.asset_id NOT IN (" + ",".join("?" for _ in range(excluded_count)) + ")" if excluded_count else ""
    )
    return (
        "SELECT t.asset_id AS asset_id, SUM(CASE t.kind WHEN 'tag' THEN ? ELSE ? END) AS score "
        f"FROM asset_terms AS t WHERE {match_cond}{exclusion} "
        "GROUP BY t.asset_id ORDER BY score DESC, t.asset_id ASC LIMIT ?"
    )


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
    """SQL 侧借助 asset_terms 覆盖索引完成匹配、聚合并只返回 Top K。"""
    match_cond, match_params = _term_match_clause("t.term", query_norm.casefold(), [term.casefold() for term in terms])
    if exclude_asset_ids is not None and len(exclude_asset_ids) <= 400:
        sql = _rank_terms_sql(match_cond, len(exclude_asset_ids))
        sql_params: list[object] = [
            tag_weight,
            keyword_weight,
            *match_params,
            *exclude_asset_ids,
            k,
        ]
    else:
        where, params = candidate_filter_sql(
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
        sql = _rank_tag_sql(where, match_cond)
        sql_params = [tag_weight, keyword_weight, *params, *match_params, k]
    try:
        rows = conn.execute(sql, sql_params).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("检索候选匹配失败") from exc
    return [(str(row["asset_id"]), float(row["score"])) for row in rows]
