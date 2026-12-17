"""FTS5 全文检索 SQL（trigram 长词 BM25 + 短词 LIKE 降级）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from cubby_library.errors import CubbyError


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def fts_long_candidates(
    conn: sqlite3.Connection,
    terms: Sequence[str],
    limit: int,
) -> list[tuple[str, float]]:
    """返回 (asset_id, bm25_raw)（raw 已取负，越大越相关），按相关度降序。"""
    expr = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
    sql = (
        "SELECT asset_id, bm25(assets_fts, 0.0, 1.5, 1.0, 1.2, 0.8, 0.7, 0.8) AS score "
        "FROM assets_fts WHERE assets_fts MATCH ? ORDER BY score ASC LIMIT ?"
    )
    try:
        rows = conn.execute(sql, (expr, limit)).fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "全文检索失败", hint="检查 FTS 索引状态") from exc
    return [(str(row["asset_id"]), -float(row["score"])) for row in rows]


def fts_short_candidates(conn: sqlite3.Connection, term: str, limit: int) -> list[str]:
    """短词（<3 字符）在 FTS 表文本列上做 LIKE 匹配。"""
    pattern = f"%{_escape_like(term)}%"
    sql = (
        "SELECT DISTINCT asset_id FROM assets_fts WHERE caption LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\' "
        "OR extra_keywords LIKE ? ESCAPE '\\' OR attributes_text LIKE ? ESCAPE '\\' LIMIT ?"
    )
    try:
        rows = conn.execute(sql, (pattern, pattern, pattern, pattern, limit)).fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "短词全文检索失败", hint="检查 FTS 索引状态") from exc
    return [str(row["asset_id"]) for row in rows]
