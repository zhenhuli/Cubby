"""FTS5 全文检索 SQL（trigram 长词 BM25 + 短词 LIKE 降级）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from cubby_library.errors import CubbyError


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _filter_join(filter_sql: str | None) -> tuple[str, str]:
    """返回 (JOIN 片段, 追加的 WHERE 条件)；无硬过滤时保持原 SQL 结构。"""
    if not filter_sql:
        return "", ""
    return " JOIN assets ON assets.asset_id = assets_fts.asset_id", f" AND ({filter_sql})"


def fts_long_candidates(
    conn: sqlite3.Connection,
    terms: Sequence[str],
    limit: int,
    *,
    filter_sql: str | None = None,
    filter_params: Sequence[object] = (),
) -> list[tuple[str, float]]:
    """返回 (asset_id, bm25_raw)（raw 已取负，越大越相关），按相关度降序。"""
    expr = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
    join, extra = _filter_join(filter_sql)
    sql = (
        "SELECT assets_fts.asset_id AS asset_id, bm25(assets_fts, 0.0, 1.5, 1.0, 1.2, 0.8, 0.7, 0.8) AS score "
        f"FROM assets_fts{join} WHERE assets_fts MATCH ?{extra} ORDER BY score ASC LIMIT ?"
    )
    params: list[object] = [expr, *(filter_params if filter_sql else ()), limit]
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "全文检索失败", hint="检查 FTS 索引状态") from exc
    return [(str(row["asset_id"]), -float(row["score"])) for row in rows]


def fts_short_candidates(
    conn: sqlite3.Connection,
    term: str,
    limit: int,
    *,
    filter_sql: str | None = None,
    filter_params: Sequence[object] = (),
) -> list[str]:
    """短词（<3 字符）在 FTS 表文本列上做 LIKE 匹配。"""
    pattern = f"%{_escape_like(term)}%"
    join, extra = _filter_join(filter_sql)
    like = (
        "assets_fts.caption LIKE ? ESCAPE '\\' OR assets_fts.description LIKE ? ESCAPE '\\' "
        "OR assets_fts.tags LIKE ? ESCAPE '\\' OR assets_fts.extra_keywords LIKE ? ESCAPE '\\' "
        "OR assets_fts.transcript LIKE ? ESCAPE '\\' OR assets_fts.attributes_text LIKE ? ESCAPE '\\'"
    )
    sql = (
        f"SELECT DISTINCT assets_fts.asset_id AS asset_id FROM assets_fts{join} "
        f"WHERE ({like}){extra} ORDER BY assets_fts.asset_id LIMIT ?"
    )
    params: list[object] = [
        pattern,
        pattern,
        pattern,
        pattern,
        pattern,
        pattern,
        *(filter_params if filter_sql else ()),
        limit,
    ]
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "短词全文检索失败", hint="检查 FTS 索引状态") from exc
    return [str(row["asset_id"]) for row in rows]
