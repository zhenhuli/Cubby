"""治理应用服务：健康度、标签、词表、审计与用量（docs/06 §4–6、docs/04 §4）。"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cubby_library.auth.principal import Principal, require_host
from cubby_library.config import Config
from cubby_library.embedding.provider import VectorStates, image_model_name, text_model_name
from cubby_library.embedding.worker import VectorRuntime
from cubby_library.errors import CubbyError
from cubby_library.storage.audit import AuditEntry, count_audit, list_audit, record_audit
from cubby_library.storage.db import connect, transaction, utc_now_iso
from cubby_library.storage.embeddings import VectorPresence, load_presence
from cubby_library.storage.usage import list_usage_events
from cubby_library.validation import (
    load_vocabulary,
    raise_invalid,
    validate_vocabulary_data,
    vocabulary_path,
)
from cubby_library.validation.common import field_error

_JSON_COLUMNS = ("extra_keywords_json", "attributes_json", "technical_json")
_MEDIA_TYPES = ("image", "video", "audio")


def _storage_bytes(root: Path) -> int:
    if not root.is_dir():
        return 0
    total = 0
    for path in root.rglob("*"):
        if not path.is_file() or path.name.endswith(".part"):
            continue
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


def _json_columns_ok(row: sqlite3.Row) -> bool:
    for column in _JSON_COLUMNS:
        try:
            json.loads(str(row[column]))
        except (TypeError, json.JSONDecodeError):
            return False
    return True


def _scan_assets(conn: sqlite3.Connection, issues: list[str]) -> dict[str, Any]:
    counts: dict[str, Any] = {
        "total_assets": 0,
        "active": 0,
        "archived": 0,
        "by_media_type": {media: 0 for media in _MEDIA_TYPES},
        "by_category": {},
        "videos_missing_preview": 0,
    }
    sql = (
        "SELECT status, media_type, category, preview_key, extra_keywords_json, attributes_json, technical_json "
        "FROM assets"
    )
    try:
        rows = conn.execute(sql).fetchall()
    except sqlite3.Error:
        issues.append("数据库读取资产失败")
        return counts
    corrupted = False
    for row in rows:
        counts["total_assets"] += 1
        status = str(row["status"])
        if status in {"active", "archived"}:
            counts[status] += 1
        media_type = str(row["media_type"])
        if media_type in counts["by_media_type"]:
            counts["by_media_type"][media_type] += 1
        category = str(row["category"])
        counts["by_category"][category] = int(counts["by_category"].get(category, 0)) + 1
        if media_type == "video" and not row["preview_key"]:
            counts["videos_missing_preview"] += 1
        if not _json_columns_ok(row):
            corrupted = True
    if corrupted:
        issues.append("资产 JSON 列损坏")
    return counts


def _tag_stats(conn: sqlite3.Connection, issues: list[str]) -> dict[str, Any]:
    try:
        rows = conn.execute(
            "SELECT tag, COUNT(*) AS total FROM asset_tags GROUP BY tag ORDER BY total DESC, tag ASC"
        ).fetchall()
        untagged_row = conn.execute(
            "SELECT COUNT(*) AS total FROM assets a WHERE NOT EXISTS "
            "(SELECT 1 FROM asset_tags t WHERE t.asset_id=a.asset_id)"
        ).fetchone()
    except sqlite3.Error:
        issues.append("标签统计失败")
        return {"total_tags": 0, "top_tags": [], "untagged_assets": 0}
    items = [{"tag": str(row["tag"]), "count": int(row["total"])} for row in rows]
    untagged = int(untagged_row["total"]) if untagged_row is not None else 0
    return {"total_tags": len(items), "top_tags": items[:10], "untagged_assets": untagged}


def _retrieval_report(
    config: Config,
    models: Mapping[str, Any],
    stats: Mapping[str, Any],
    presence: VectorPresence,
) -> dict[str, Any]:
    total = int(stats["total_assets"])
    by_media = stats["by_media_type"]
    text_info = models["text"]
    image_info = models["image"]
    text_ready = min(len(presence.ready_text), total)
    image_eligible = int(by_media["image"]) + int(by_media["video"])
    image_ready = min(len(presence.ready_image), image_eligible)
    failed_text = len(presence.failed_text) if text_info.available else 0
    failed_image = len(presence.failed_image) if image_info.available else 0
    pending_text = 0 if not text_info.available else max(0, total - text_ready - failed_text)
    pending_image = 0 if not image_info.available else max(0, image_eligible - image_ready - failed_image)
    return {
        "vector_mode": config.vector.mode,
        "text_model": text_info.to_dict(),
        "image_model": image_info.to_dict(),
        "pending_vectors": {"text": pending_text, "image": pending_image},
        "failed_vectors": {"text": failed_text, "image": failed_image},
        "coverage": {
            "text": {"ready": text_ready, "total": total},
            "image": {"ready": image_ready, "total": image_eligible},
        },
    }


def _usage_report(days: int, since: str, events: list[Any]) -> dict[str, Any]:
    counts = {"search": 0, "ingest": 0, "download": 0}
    by_media = {media: 0 for media in _MEDIA_TYPES}
    by_variant = {"original": 0, "preview": 0, "proxy": 0}
    by_actor: dict[str, int] = {}
    for event in events:
        if event.event_type in counts:
            counts[event.event_type] += 1
        if event.event_type == "ingest" and isinstance(event.meta.get("media_type"), str):
            media_type = str(event.meta["media_type"])
            if media_type in by_media:
                by_media[media_type] += 1
        if event.event_type == "download" and isinstance(event.meta.get("variant"), str):
            variant = str(event.meta["variant"])
            if variant in by_variant:
                by_variant[variant] += 1
        by_actor[event.actor] = by_actor.get(event.actor, 0) + 1
    actors = [
        {"actor": actor, "count": count} for actor, count in sorted(by_actor.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return {
        "period_days": days,
        "since": since,
        "search_count": counts["search"],
        "ingest_count": counts["ingest"],
        "download_count": counts["download"],
        "total_events": len(events),
        "by_event_type": counts,
        "by_media_type": by_media,
        "download_by_variant": by_variant,
        "by_actor": actors,
    }


def _audit_to_dict(entry: AuditEntry) -> dict[str, Any]:
    return {
        "id": entry.id,
        "ts": entry.ts,
        "actor": entry.actor,
        "action": entry.action,
        "asset_id": entry.asset_id,
        "detail": entry.detail,
    }


class GovernanceService:
    """健康度/标签/词表/审计/用量/向量重算入口。"""

    def __init__(
        self,
        *,
        home: Path,
        config: Config,
        db_path: Path,
        objects_root: Path,
        runtime: VectorRuntime,
    ) -> None:
        self.home = home
        self.config = config
        self.db_path = db_path
        self.objects_root = objects_root
        self.runtime = runtime
        self.provider = runtime.provider
        self.vectors = VectorStates(home, config, provider=self.provider)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def vocabulary(self) -> dict[str, Any]:
        return load_vocabulary(self.home)

    def update_vocabulary(self, principal: Principal, payload: Mapping[str, Any]) -> dict[str, Any]:
        require_host(principal)
        try:
            normalized = validate_vocabulary_data(dict(payload))
        except CubbyError as exc:
            if exc.code == "CONFIG_ERROR":
                raise CubbyError("INVALID_ARGUMENT", exc.message, hint=exc.hint, details=exc.details) from exc
            raise
        current = load_vocabulary(self.home)
        new_version = int(current.get("version", 0)) + 1
        data = dict(normalized)
        data["version"] = new_version
        path = vocabulary_path(self.home)
        tmp = path.with_name(f"{path.name}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            with suppress(OSError):
                tmp.unlink()
            raise CubbyError("STORAGE_ERROR", "写入词表失败", hint="检查 config/ 目录权限") from exc
        detail = {
            "version": new_version,
            "groups": len(data["groups"]),
            "aliases": len(data["aliases"]),
            "forbidden": len(data["forbidden"]),
        }
        with self._connection() as conn, transaction(conn):
            record_audit(conn, actor=principal.actor, action="vocabulary.update", detail=detail)
        return data

    def record_server_mode(self, principal: Principal, mode: str, host: str) -> None:
        """记录服务模式切换审计（仅主机主人可触发）。"""
        require_host(principal)
        with self._connection() as conn, transaction(conn):
            record_audit(conn, actor=principal.actor, action="server.mode", detail={"mode": mode, "host": host})

    def tags(self) -> dict[str, Any]:
        with self._connection() as conn:
            items = self._all_tags(conn)
        return {"items": items, "total": len(items)}

    def _all_tags(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        try:
            rows = conn.execute(
                "SELECT tag, COUNT(*) AS total FROM asset_tags GROUP BY tag ORDER BY total DESC, tag ASC"
            ).fetchall()
        except sqlite3.Error as exc:
            raise CubbyError("STORAGE_ERROR", "读取标签统计失败", hint="检查数据库状态") from exc
        return [{"tag": str(row["tag"]), "count": int(row["total"])} for row in rows]

    def _vocabulary_status(self) -> tuple[bool, str]:
        if not vocabulary_path(self.home).is_file():
            return False, "未配置词表（仅提示）：可由主机主人通过 PUT /api/vocabulary 或 config/vocabulary.json 配置"
        try:
            load_vocabulary(self.home)
        except CubbyError as exc:
            return False, f"词表文件非法：{exc.message}"
        return True, ""

    def health(self) -> dict[str, Any]:
        models = self.provider.model_infos()
        issues: list[str] = []
        with self._connection() as conn:
            stats = _scan_assets(conn, issues)
            tags = _tag_stats(conn, issues)
            presence = self._load_presence(conn, issues)
            self._check_fts(conn, issues)
        vocab_configured, vocab_hint = self._vocabulary_status()
        overall = dict(stats)
        overall["storage_bytes"] = _storage_bytes(self.objects_root)
        integrity = {
            "database": "ok" if not issues else "degraded",
            "issues": issues,
            "videos_missing_preview": stats["videos_missing_preview"],
            "vocabulary_configured": vocab_configured,
            "vocabulary_hint": vocab_hint,
        }
        return {
            "generated_at": utc_now_iso(),
            "overall": overall,
            "retrieval": _retrieval_report(self.config, models, stats, presence),
            "integrity": integrity,
            "tags": tags,
        }

    def _load_presence(self, conn: sqlite3.Connection, issues: list[str]) -> VectorPresence:
        try:
            return load_presence(
                conn,
                text_model=text_model_name(self.config),
                image_model=image_model_name(self.config),
            )
        except CubbyError:
            issues.append("向量统计读取失败")
            empty: frozenset[str] = frozenset()
            return VectorPresence(empty, empty, empty, empty)

    def _check_fts(self, conn: sqlite3.Connection, issues: list[str]) -> None:
        try:
            conn.execute("SELECT COUNT(*) FROM assets_fts").fetchone()
        except sqlite3.Error:
            issues.append("全文索引不可用")

    def audit(
        self,
        principal: Principal,
        *,
        limit: int = 50,
        offset: int = 0,
        action: str | None = None,
        asset_id: str | None = None,
        actor: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> dict[str, Any]:
        require_host(principal)
        with self._connection() as conn:
            entries = list_audit(
                conn,
                limit=limit,
                offset=offset,
                action=action,
                asset_id=asset_id,
                actor=actor,
                since=since,
                until=until,
            )
            total = count_audit(conn, action=action, asset_id=asset_id, actor=actor, since=since, until=until)
        return {
            "items": [_audit_to_dict(entry) for entry in entries],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def usage(self, principal: Principal, days: int | None = None) -> dict[str, Any]:
        require_host(principal)
        period = self.config.retention.usage_days if days is None else days
        if isinstance(period, bool) or not isinstance(period, int) or not 1 <= period <= 3650:
            raise_invalid([field_error("days", "range", "days 必须在 1–3650 之间", "传入合理天数")])
        since = (datetime.now(UTC) - timedelta(days=period)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._connection() as conn:
            events = list_usage_events(conn, since=since)
        return _usage_report(period, since, events)

    def reindex(self, principal: Principal) -> dict[str, Any]:
        require_host(principal)
        self.provider.reload()
        models = self.provider.model_infos()
        text_info = models["text"]
        image_info = models["image"]
        if not text_info.available and not image_info.available:
            raise CubbyError(
                "MODEL_UNAVAILABLE",
                "向量模型不可用，无法重算",
                hint="先运行 cubby models pull text/image 拉取模型",
                details={"models": {kind: info.to_dict() for kind, info in models.items()}},
            )
        self.runtime.enqueue_all()
        notes: list[str] = []
        if not text_info.available:
            notes.append("vector: unavailable")
        if not image_info.available:
            notes.append("visual: unavailable")
        return {
            "ok": True,
            "enqueued": True,
            "models": {kind: info.to_dict() for kind, info in models.items()},
            "notes": notes,
        }
