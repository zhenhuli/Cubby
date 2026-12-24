"""全文检索 SQL：assets_fts(trigram) 与 assets_token_fts(词项) 同事务维护，词项表单 SQL 全局 BM25（docs/05 §3.2）。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

from cubby_library.errors import CubbyError
from cubby_library.storage.token_index import attributes_search_text, build_token_columns, fts_match_expr

# 顺序对应 assets_token_fts 列：asset_id, caption, tags, extra_keywords, description,
# filename, category_text, attributes_text, transcript
_TOKEN_BM25_WEIGHTS = "0.0, 1.5, 1.2, 0.8, 1.0, 1.4, 0.9, 0.8, 0.7"


def insert_fts_pair(
    conn: sqlite3.Connection,
    *,
    asset_id: str,
    caption: str,
    description: str,
    tags: Sequence[str],
    extra_keywords: Sequence[str],
    attributes: Mapping[str, Any],
    transcript: str,
    source_filename: str,
    media_type: str,
    category: str,
) -> None:
    """同事务写入两张 FTS 表；assets_fts.tags 只写标签，token 表写预处理词项 token。"""
    tag_text = " ".join(tags)
    attr_text = attributes_search_text(attributes)
    token_cols = build_token_columns(
        caption=caption,
        tags=tags,
        extra_keywords=extra_keywords,
        description=description,
        source_filename=source_filename,
        media_type=media_type,
        category=category,
        attributes=attributes,
        transcript=transcript,
    )
    try:
        conn.execute(
            "INSERT INTO assets_fts(asset_id, caption, description, tags, extra_keywords, transcript, attributes_text) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (asset_id, caption, description, tag_text, " ".join(extra_keywords), transcript, attr_text),
        )
        conn.execute(
            "INSERT INTO assets_token_fts(asset_id, caption, tags, extra_keywords, description, filename, "
            "category_text, attributes_text, transcript) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (asset_id, *token_cols),
        )
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "写入全文索引失败", hint="检查 FTS 索引状态") from exc


def delete_fts_pair(conn: sqlite3.Connection, asset_id: str) -> None:
    """同事务删除两张 FTS 表中指定资产的索引行。"""
    try:
        conn.execute("DELETE FROM assets_fts WHERE asset_id=?", (asset_id,))
        conn.execute("DELETE FROM assets_token_fts WHERE asset_id=?", (asset_id,))
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "删除全文索引失败", hint="检查 FTS 索引状态") from exc


def rebuild_all_fts(conn: sqlite3.Connection) -> int:
    """迁移 6 回填：清空并重建两张 FTS 表全部行（须在迁移事务内调用），返回资产行数。"""
    conn.execute("DELETE FROM assets_fts")
    conn.execute("DELETE FROM assets_token_fts")
    tags_map: dict[str, list[str]] = {}
    for row in conn.execute("SELECT asset_id, tag FROM asset_tags ORDER BY rowid ASC").fetchall():
        tags_map.setdefault(str(row["asset_id"]), []).append(str(row["tag"]))
    rows = conn.execute(
        "SELECT asset_id, caption, description, extra_keywords_json, attributes_json, transcript, technical_json, "
        "media_type, category FROM assets ORDER BY rowid ASC"
    ).fetchall()
    for row in rows:
        technical = json.loads(str(row["technical_json"] or "{}"))
        extra = json.loads(str(row["extra_keywords_json"] or "[]"))
        attrs = json.loads(str(row["attributes_json"] or "{}"))
        source_filename = str(technical.get("source_filename") or "") if isinstance(technical, dict) else ""
        insert_fts_pair(
            conn,
            asset_id=str(row["asset_id"]),
            caption=str(row["caption"]),
            description=str(row["description"]),
            tags=tags_map.get(str(row["asset_id"]), []),
            extra_keywords=[str(item) for item in extra],
            attributes=attrs if isinstance(attrs, dict) else {},
            transcript=str(row["transcript"]),
            source_filename=source_filename,
            media_type=str(row["media_type"]),
            category=str(row["category"]),
        )
    return len(rows)


def token_fts_candidates(
    conn: sqlite3.Connection,
    terms: Sequence[str],
    limit: int,
    *,
    filter_sql: str | None = None,
    filter_params: Sequence[object] = (),
) -> list[tuple[str, float]]:
    """单条 SQL：词项 MATCH + 硬过滤下推后按全局 bm25 排序取 Top limit；返回 (asset_id, 越大越相关的 -bm25 分)。"""
    expr = fts_match_expr(terms)
    if not expr or limit <= 0:
        return []
    where_sql = (
        f" WHERE assets_token_fts MATCH ? AND ({filter_sql})" if filter_sql else " WHERE assets_token_fts MATCH ?"
    )
    sql = (
        f"SELECT assets_token_fts.asset_id AS asset_id, bm25(assets_token_fts, {_TOKEN_BM25_WEIGHTS}) AS score "
        f"FROM assets_token_fts JOIN assets ON assets.asset_id = assets_token_fts.asset_id"
        f"{where_sql} ORDER BY score ASC LIMIT ?"
    )
    params: list[object] = [expr, *(filter_params if filter_sql else ()), limit]
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error as exc:
        raise CubbyError("STORAGE_ERROR", "全文检索失败", hint="检查 FTS 索引状态") from exc
    return [(str(row["asset_id"]), -float(row["score"])) for row in rows]
