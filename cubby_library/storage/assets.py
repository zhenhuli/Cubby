"""资产主表、标签边表与 FTS 的 SQL 存取（docs/03 §4、§7）。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from cubby_library.errors import CubbyError
from cubby_library.storage.db import utc_now_iso
from cubby_library.storage.search import delete_fts_pair, insert_fts_pair

ASSET_COLUMNS = (
    "asset_id, asset_key, file_hash, media_type, category, caption, description, "
    "extra_keywords_json, attributes_json, transcript, technical_json, preview_key, proxy_key, "
    "status, revision, owner, batch_id, created_at, updated_at, archived_at"
)


@dataclass(frozen=True)
class AssetRow:
    """assets 表一行的强类型表示；JSON 列已解析。"""

    asset_id: str
    asset_key: str
    file_hash: str
    media_type: str
    category: str
    caption: str
    description: str
    extra_keywords: list[str]
    attributes: dict[str, Any]
    transcript: str
    technical: dict[str, Any]
    preview_key: str | None
    proxy_key: str | None
    status: str
    revision: int
    owner: str
    batch_id: str
    created_at: str
    updated_at: str
    archived_at: str | None


@dataclass(frozen=True)
class ScoringRow:
    """重排打分的轻量资产行：不解析 technical 等无关 JSON/字段。"""

    asset_id: str
    media_type: str
    caption: str
    description: str
    extra_keywords: list[str]
    attributes: dict[str, Any]
    transcript: str
    preview_key: str | None
    created_at: str
    source_filename: str = ""


def _storage_error(message: str, hint: str = "检查数据库完整性") -> CubbyError:
    return CubbyError("STORAGE_ERROR", message, hint=hint)


def _parse_json_columns(row: sqlite3.Row) -> tuple[list[str], dict[str, Any], dict[str, Any]]:
    try:
        extra = json.loads(str(row["extra_keywords_json"]))
        attributes = json.loads(str(row["attributes_json"]))
        technical = json.loads(str(row["technical_json"]))
    except (TypeError, json.JSONDecodeError) as exc:
        raise _storage_error("资产 JSON 列损坏") from exc
    if not isinstance(extra, list) or not all(isinstance(item, str) for item in extra):
        raise _storage_error("资产 extra_keywords_json 结构损坏")
    if not isinstance(attributes, dict) or not isinstance(technical, dict):
        raise _storage_error("资产 attributes/technical 结构损坏")
    return [str(item) for item in extra], dict(attributes), dict(technical)


def asset_row_from_row(row: sqlite3.Row) -> AssetRow:
    """把 SQLite 行转换为 AssetRow；JSON 列损坏抛 STORAGE_ERROR。"""
    extra, attributes, technical = _parse_json_columns(row)
    raw_preview = row["preview_key"]
    raw_proxy = row["proxy_key"]
    raw_archived = row["archived_at"]
    return AssetRow(
        asset_id=str(row["asset_id"]),
        asset_key=str(row["asset_key"]),
        file_hash=str(row["file_hash"]),
        media_type=str(row["media_type"]),
        category=str(row["category"]),
        caption=str(row["caption"]),
        description=str(row["description"]),
        extra_keywords=extra,
        attributes=attributes,
        transcript=str(row["transcript"]),
        technical=technical,
        preview_key=str(raw_preview) if raw_preview is not None else None,
        proxy_key=str(raw_proxy) if raw_proxy is not None else None,
        status=str(row["status"]),
        revision=int(row["revision"]),
        owner=str(row["owner"]),
        batch_id=str(row["batch_id"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        archived_at=str(raw_archived) if raw_archived is not None else None,
    )


def _fetch_one(conn: sqlite3.Connection, sql: str, params: tuple[object, ...]) -> AssetRow | None:
    try:
        row = conn.execute(sql, params).fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("读取资产失败") from exc
    return asset_row_from_row(row) if row is not None else None


def get_asset_row(conn: sqlite3.Connection, asset_id: str) -> AssetRow | None:
    return _fetch_one(conn, f"SELECT {ASSET_COLUMNS} FROM assets WHERE asset_id=?", (asset_id,))


def get_asset_by_hash(conn: sqlite3.Connection, file_hash: str) -> AssetRow | None:
    return _fetch_one(conn, f"SELECT {ASSET_COLUMNS} FROM assets WHERE file_hash=?", (file_hash,))


def get_asset_by_key(conn: sqlite3.Connection, asset_key: str) -> AssetRow | None:
    return _fetch_one(conn, f"SELECT {ASSET_COLUMNS} FROM assets WHERE asset_key=?", (asset_key,))


def get_asset_tags(conn: sqlite3.Connection, asset_id: str) -> list[str]:
    try:
        rows = conn.execute("SELECT tag FROM asset_tags WHERE asset_id=? ORDER BY rowid ASC", (asset_id,)).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取资产标签失败") from exc
    return [str(row["tag"]) for row in rows]


def _json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def insert_asset_row(conn: sqlite3.Connection, row: AssetRow) -> None:
    """插入资产主表行；唯一性冲突统一转为 CONFLICT。"""
    sql = f"INSERT INTO assets({ASSET_COLUMNS}) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    params = (
        row.asset_id,
        row.asset_key,
        row.file_hash,
        row.media_type,
        row.category,
        row.caption,
        row.description,
        _json_text(row.extra_keywords),
        _json_text(row.attributes),
        row.transcript,
        _json_text(row.technical),
        row.preview_key,
        row.proxy_key,
        row.status,
        row.revision,
        row.owner,
        row.batch_id,
        row.created_at,
        row.updated_at,
        row.archived_at,
    )
    try:
        conn.execute(sql, params)
    except sqlite3.IntegrityError as exc:
        raise CubbyError("CONFLICT", "资产唯一字段冲突", hint="检查 file_hash/asset_key") from exc
    except sqlite3.Error as exc:
        raise _storage_error("写入资产失败") from exc


def update_asset_row(conn: sqlite3.Connection, row: AssetRow) -> bool:
    """更新可写列与状态/修订号；返回是否命中记录。"""
    sql = (
        "UPDATE assets SET category=?, caption=?, description=?, extra_keywords_json=?, attributes_json=?, "
        "transcript=?, preview_key=?, proxy_key=?, status=?, revision=?, batch_id=?, updated_at=?, archived_at=? "
        "WHERE asset_id=?"
    )
    params = (
        row.category,
        row.caption,
        row.description,
        _json_text(row.extra_keywords),
        _json_text(row.attributes),
        row.transcript,
        row.preview_key,
        row.proxy_key,
        row.status,
        row.revision,
        row.batch_id,
        row.updated_at,
        row.archived_at,
        row.asset_id,
    )
    try:
        cursor = conn.execute(sql, params)
    except sqlite3.Error as exc:
        raise _storage_error("更新资产失败") from exc
    return cursor.rowcount > 0


def delete_asset_row(conn: sqlite3.Connection, asset_id: str) -> bool:
    try:
        cursor = conn.execute("DELETE FROM assets WHERE asset_id=?", (asset_id,))
    except sqlite3.Error as exc:
        raise _storage_error("删除资产失败") from exc
    return cursor.rowcount > 0


def replace_asset_tags(
    conn: sqlite3.Connection,
    asset_id: str,
    tags: list[str],
    *,
    created_at: str | None = None,
    origin: str = "manual",
) -> None:
    """重建标签边表（保序插入，便于按 rowid 还原标签顺序）。"""
    stamp = created_at or utc_now_iso()
    try:
        conn.execute("DELETE FROM asset_tags WHERE asset_id=?", (asset_id,))
        conn.executemany(
            "INSERT INTO asset_tags(asset_id, tag, origin, created_at) VALUES(?, ?, ?, ?)",
            [(asset_id, tag, origin, stamp) for tag in tags],
        )
    except sqlite3.Error as exc:
        raise _storage_error("写入资产标签失败") from exc


def delete_fts_row(conn: sqlite3.Connection, asset_id: str) -> None:
    delete_fts_pair(conn, asset_id)


def insert_fts_row(conn: sqlite3.Connection, row: AssetRow, tags: list[str]) -> None:
    """写入全文索引（assets_fts 与词项表 assets_token_fts），tags 列只含标签避免关键词双倍计权。"""
    raw_source = row.technical.get("source_filename")
    insert_fts_pair(
        conn,
        asset_id=row.asset_id,
        caption=row.caption,
        description=row.description,
        tags=tags,
        extra_keywords=row.extra_keywords,
        attributes=row.attributes,
        transcript=row.transcript,
        source_filename=str(raw_source) if raw_source is not None else "",
        media_type=row.media_type,
        category=row.category,
    )


def rebuild_fts_row(conn: sqlite3.Connection, row: AssetRow, tags: list[str]) -> None:
    delete_fts_row(conn, row.asset_id)
    insert_fts_row(conn, row, tags)


def find_referencing_asset_id(conn: sqlite3.Connection, object_key: str) -> str | None:
    """返回引用该对象 key 的任一资产 ID（asset/preview/proxy 三列）。"""
    try:
        row = conn.execute(
            "SELECT asset_id FROM assets WHERE asset_key=? OR preview_key=? OR proxy_key=? LIMIT 1",
            (object_key, object_key, object_key),
        ).fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("查询对象引用失败") from exc
    return str(row["asset_id"]) if row is not None else None


def candidate_filter_sql(
    *,
    status: str,
    media_type: str | None,
    category: str | None,
    owner: str | None,
    batch_id: str | None,
    include_tags: list[str] | None,
    exclude_tags: list[str] | None,
    duration_min: float | None,
    duration_max: float | None,
    exclude_asset_ids: Sequence[str] | None = None,
) -> tuple[str, list[object]]:
    """返回与列表/检索共用的硬过滤 SQL 条件（列以 assets 表名限定）及参数。"""
    conditions = ["assets.status=?"]
    params: list[object] = [status]
    for column, value in (("media_type", media_type), ("category", category), ("owner", owner), ("batch_id", batch_id)):
        if value is not None:
            conditions.append(f"assets.{column}=?")
            params.append(value)
    for tag in include_tags or []:
        conditions.append("EXISTS (SELECT 1 FROM asset_tags t WHERE t.asset_id=assets.asset_id AND t.tag=?)")
        params.append(tag)
    for tag in exclude_tags or []:
        conditions.append("NOT EXISTS (SELECT 1 FROM asset_tags t WHERE t.asset_id=assets.asset_id AND t.tag=?)")
        params.append(tag)
    if duration_min is not None or duration_max is not None:
        conditions.append("json_extract(assets.technical_json, '$.duration') IS NOT NULL")
        conditions.append("json_type(assets.technical_json, '$.duration') IN ('integer', 'real')")
        if duration_min is not None:
            conditions.append("CAST(json_extract(assets.technical_json, '$.duration') AS REAL) >= ?")
            params.append(duration_min)
        if duration_max is not None:
            conditions.append("CAST(json_extract(assets.technical_json, '$.duration') AS REAL) <= ?")
            params.append(duration_max)
    excl = list(dict.fromkeys(str(x) for x in exclude_asset_ids or () if x))
    if excl:
        conditions.append(f"assets.asset_id NOT IN ({','.join('?' for _ in excl)})")
        params.extend(excl)
    return " AND ".join(conditions), params


def list_assets_filtered(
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
) -> list[AssetRow]:
    """按硬过滤条件返回全部候选资产（按 created_at 倒序、asset_id 升序）。"""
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
    sql = f"SELECT {ASSET_COLUMNS} FROM assets WHERE {where} ORDER BY created_at DESC, asset_id ASC"
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("查询资产列表失败") from exc
    return [asset_row_from_row(row) for row in rows]


def count_assets_filtered(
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
    exclude_asset_ids: Sequence[str] | None = None,
) -> int:
    """统计硬过滤命中的资产总数（列表分页用）。"""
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
        exclude_asset_ids=exclude_asset_ids,
    )
    try:
        row = conn.execute(f"SELECT COUNT(*) AS total FROM assets WHERE {where}", params).fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("统计资产列表失败") from exc
    return int(row["total"]) if row is not None else 0


def list_assets_page(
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
    sort: str = "relevance",
    limit: int = 20,
    offset: int = 0,
    exclude_asset_ids: Sequence[str] | None = None,
) -> list[AssetRow]:
    """SQL 分页读取资产，避免空查询列表加载全库。"""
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
        exclude_asset_ids=exclude_asset_ids,
    )
    order = "created_at ASC, asset_id ASC" if sort == "created_at_asc" else "created_at DESC, asset_id ASC"
    sql = f"SELECT {ASSET_COLUMNS} FROM assets WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?"
    try:
        rows = conn.execute(sql, [*params, limit, offset]).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("分页查询资产失败") from exc
    return [asset_row_from_row(row) for row in rows]


def load_assets_by_ids(conn: sqlite3.Connection, asset_ids: list[str]) -> dict[str, AssetRow]:
    """按 ID 批量读取资产行（供检索候选装载）。"""
    result: dict[str, AssetRow] = {}
    for start in range(0, len(asset_ids), 400):
        chunk = asset_ids[start : start + 400]
        placeholders = ",".join("?" for _ in chunk)
        try:
            rows = conn.execute(
                f"SELECT {ASSET_COLUMNS} FROM assets WHERE asset_id IN ({placeholders})", chunk
            ).fetchall()
        except sqlite3.Error as exc:
            raise _storage_error("批量读取资产失败") from exc
        for row in rows:
            parsed = asset_row_from_row(row)
            result[parsed.asset_id] = parsed
    return result


_SCORING_COLUMNS = (
    "asset_id, media_type, caption, description, extra_keywords_json, attributes_json, transcript, preview_key, "
    "created_at, COALESCE(json_extract(technical_json, '$.source_filename'), '') AS source_filename, "
    "CASE WHEN json_valid(technical_json) THEN json_type(technical_json) ELSE 'invalid' END AS "
    "technical_type"
)


def scoring_row_from_row(row: sqlite3.Row) -> ScoringRow:
    """解析重排所需字段；仍校验 JSON 结构完整性，与 AssetRow 抛同样的存储错误。"""
    if str(row["technical_type"]) != "object":
        raise _storage_error("资产 JSON 列损坏")
    try:
        extra = json.loads(str(row["extra_keywords_json"]))
        attributes = json.loads(str(row["attributes_json"]))
    except (TypeError, json.JSONDecodeError) as exc:
        raise _storage_error("资产 JSON 列损坏") from exc
    if not isinstance(extra, list) or not all(isinstance(item, str) for item in extra):
        raise _storage_error("资产 extra_keywords_json 结构损坏")
    if not isinstance(attributes, dict):
        raise _storage_error("资产 attributes/technical 结构损坏")
    raw_preview = row["preview_key"]
    return ScoringRow(
        asset_id=str(row["asset_id"]),
        media_type=str(row["media_type"]),
        caption=str(row["caption"]),
        description=str(row["description"]),
        extra_keywords=[str(item) for item in extra],
        attributes=dict(attributes),
        transcript=str(row["transcript"]),
        preview_key=str(raw_preview) if raw_preview is not None else None,
        created_at=str(row["created_at"]),
        source_filename=(
            str(row["source_filename"])
            if "source_filename" in tuple(row.keys()) and row["source_filename"] is not None
            else ""
        ),
    )


def load_scoring_rows(conn: sqlite3.Connection, asset_ids: list[str]) -> dict[str, ScoringRow]:
    """按 ID 批量读取重排轻量行，避免为全部融合候选解析 technical 等无关字段。"""
    result: dict[str, ScoringRow] = {}
    for start in range(0, len(asset_ids), 400):
        chunk = asset_ids[start : start + 400]
        placeholders = ",".join("?" for _ in chunk)
        try:
            rows = conn.execute(
                f"SELECT {_SCORING_COLUMNS} FROM assets WHERE asset_id IN ({placeholders})", chunk
            ).fetchall()
        except sqlite3.Error as exc:
            raise _storage_error("批量读取资产失败") from exc
        for row in rows:
            parsed = scoring_row_from_row(row)
            result[parsed.asset_id] = parsed
    return result


def list_candidate_ids(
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
    exclude_asset_ids: Sequence[str] | None = None,
) -> list[str]:
    """返回硬过滤命中的资产 ID（供语义路候选集与全文路过滤）。"""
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
        exclude_asset_ids=exclude_asset_ids,
    )
    try:
        row = conn.execute(
            f"SELECT group_concat(asset_id, char(31)) AS ids FROM assets WHERE {where}", params
        ).fetchone()
    except sqlite3.Error as exc:
        raise _storage_error("读取检索候选失败") from exc
    if row is None or row["ids"] is None:
        return []
    return str(row["ids"]).split("\x1f")


def list_non_active_ids(conn: sqlite3.Connection) -> list[str]:
    """默认检索只需排除非 active 资产，避免每次查询读取全部候选 ID。"""
    try:
        rows = conn.execute("SELECT asset_id FROM assets WHERE status <> 'active'").fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取非活跃资产失败") from exc
    return [str(row["asset_id"]) for row in rows]


def load_tags_for_assets(conn: sqlite3.Connection, asset_ids: list[str]) -> dict[str, list[str]]:
    """按资产 ID 批量读取标签（保序），用于分页列表。"""
    tags: dict[str, list[str]] = {}
    for start in range(0, len(asset_ids), 400):
        chunk = asset_ids[start : start + 400]
        placeholders = ",".join("?" for _ in chunk)
        try:
            rows = conn.execute(
                f"SELECT asset_id, tag FROM asset_tags WHERE asset_id IN ({placeholders}) ORDER BY rowid ASC", chunk
            ).fetchall()
        except sqlite3.Error as exc:
            raise _storage_error("读取资产标签失败") from exc
        for row in rows:
            tags.setdefault(str(row["asset_id"]), []).append(str(row["tag"]))
    return tags


def load_tags_map(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """一次性读取全部资产标签（保序），供列表/搜索拼装响应。"""
    try:
        rows = conn.execute("SELECT asset_id, tag FROM asset_tags ORDER BY rowid ASC").fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取资产标签失败") from exc
    tags: dict[str, list[str]] = {}
    for row in rows:
        tags.setdefault(str(row["asset_id"]), []).append(str(row["tag"]))
    return tags


def list_asset_ids(conn: sqlite3.Connection) -> list[str]:
    """返回全部资产 ID（含已归档），供后台向量补齐扫描使用。"""
    try:
        rows = conn.execute("SELECT asset_id FROM assets ORDER BY created_at DESC, asset_id ASC").fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取资产 ID 列表失败") from exc
    return [str(row["asset_id"]) for row in rows]


def count_embeddings_by_modality(conn: sqlite3.Connection) -> dict[str, int]:
    try:
        rows = conn.execute(
            "SELECT modality, COUNT(*) AS total FROM asset_embeddings WHERE view='full' GROUP BY modality"
        ).fetchall()
    except sqlite3.Error as exc:
        raise _storage_error("读取向量统计失败") from exc
    return {str(row["modality"]): int(row["total"]) for row in rows}
