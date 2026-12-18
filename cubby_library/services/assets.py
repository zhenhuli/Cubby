"""资产应用服务：创建/去重、修改、归档恢复与彻底删除（docs/03 §7、docs/04 §2）。"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from cubby_library.auth.principal import Principal, require_asset_owner, require_host, require_write
from cubby_library.config import Config
from cubby_library.embedding.compose import compose_text
from cubby_library.embedding.provider import VectorStates, image_model_name, text_model_name
from cubby_library.embedding.worker import VectorRuntime
from cubby_library.errors import CubbyError
from cubby_library.services.asset_helpers import (
    asset_to_dict,
    create_response,
    duplicate_response,
    generate_asset_id,
    update_audit_detail,
)
from cubby_library.services.media import (
    image_dimensions,
    probe_asset_object,
    validate_preview_object,
    validate_proxy_object,
)
from cubby_library.services.variants import ResolvedVariant, resolve_variant
from cubby_library.storage.assets import (
    AssetRow,
    delete_asset_row,
    delete_fts_row,
    find_referencing_asset_id,
    get_asset_by_hash,
    get_asset_by_key,
    get_asset_row,
    get_asset_tags,
    insert_asset_row,
    insert_fts_row,
    rebuild_fts_row,
    replace_asset_tags,
    update_asset_row,
)
from cubby_library.storage.audit import record_audit
from cubby_library.storage.db import connect, transaction, utc_now_iso
from cubby_library.storage.embeddings import (
    VectorPresence,
    clear_asset_failures,
    clear_failure,
    delete_embedding,
    load_asset_presence,
)
from cubby_library.storage.objects import ObjectStore
from cubby_library.storage.usage import record_usage
from cubby_library.validation import (
    normalize_keywords,
    raise_invalid,
    validate_asset_create,
    validate_asset_patch,
)
from cubby_library.validation.common import field_error

_LOG = logging.getLogger(__name__)
_CATEGORIES = {"image": ("",), "video": ("clip", "raw"), "audio": ("bgm", "voice", "sfx")}
_TEXT_FIELDS = ("category", "caption", "description", "extra_keywords", "attributes", "transcript", "batch_id")


def _revision_conflict(current_revision: int) -> CubbyError:
    return CubbyError(
        "REVISION_CONFLICT",
        "资产版本已变化",
        hint="重新读取资产后再提交修改",
        details={"current_revision": current_revision},
    )


def _inline_invalid(field: str, code: str, message: str, hint: str) -> CubbyError:
    raise_invalid([field_error(field, code, message, hint)], guide="ingest")


class AssetService:
    """资产主链路服务；数据库使用短连接与显式事务。"""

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
        self.objects = ObjectStore(objects_root)
        self.runtime = runtime
        self.vectors = VectorStates(home, config, provider=runtime.provider)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def _presence(self, conn: sqlite3.Connection, asset_id: str) -> VectorPresence:
        return load_asset_presence(
            conn,
            asset_id,
            text_model=text_model_name(self.config),
            image_model=image_model_name(self.config),
        )

    def _status_from_presence(self, row: AssetRow, presence: VectorPresence) -> dict[str, str]:
        has_text, has_image, text_failed, image_failed = presence.flags(row.asset_id)
        return self.vectors.status_for(
            row.media_type,
            has_text=has_text,
            has_image=has_image,
            text_failed=text_failed,
            image_failed=image_failed,
        )

    def _asset_payload(self, conn: sqlite3.Connection, row: AssetRow) -> dict[str, Any]:
        tags = get_asset_tags(conn, row.asset_id)
        status = self._status_from_presence(row, self._presence(conn, row.asset_id))
        return asset_to_dict(row, tags, status)

    @staticmethod
    def _compose_values(row: AssetRow) -> dict[str, Any]:
        return {
            "media_type": row.media_type,
            "category": row.category,
            "caption": row.caption,
            "description": row.description,
            "extra_keywords": row.extra_keywords,
            "attributes": row.attributes,
            "transcript": row.transcript,
        }

    def _require_row(self, conn: sqlite3.Connection, asset_id: str) -> AssetRow:
        row = get_asset_row(conn, asset_id)
        if row is None:
            raise CubbyError("NOT_FOUND", "资产不存在", details={"asset_id": asset_id})
        return row

    def get_asset(self, asset_id: str) -> dict[str, Any]:
        with self._connection() as conn:
            row = self._require_row(conn, asset_id)
            return self._asset_payload(conn, row)

    def resolve_media(self, asset_id: str, variant: str) -> ResolvedVariant:
        """解析 REST 媒体/DL 变体对应的对象 key、mime 与建议文件名。"""
        with self._connection() as conn:
            row = self._require_row(conn, asset_id)
        return resolve_variant(row, variant)

    def find_duplicate(self, *, file_hash: str | None = None, asset_key: str | None = None) -> dict[str, Any]:
        if not file_hash and not asset_key:
            _inline_invalid("$", "required", "至少提供 file_hash 或 asset_key", "传文件 SHA-256 或 asset_key")
        with self._connection() as conn:
            row = get_asset_by_hash(conn, file_hash) if file_hash else get_asset_by_key(conn, str(asset_key))
            if row is None:
                return {"duplicate": False, "found": False, "asset": None, "notes": []}
            asset = self._asset_payload(conn, row)
        notes = ["duplicate_archived"] if row.status == "archived" else []
        return {"duplicate": True, "found": True, "asset": asset, "notes": notes}

    def _prepare_create(self, normalized: Mapping[str, Any]) -> tuple[str, int, str]:
        media_type = str(normalized["media_type"])
        asset_key = str(normalized["asset_key"])
        mime, size_bytes = probe_asset_object(self.objects, media_type, asset_key)
        preview_key = normalized.get("preview_key")
        proxy_key = normalized.get("proxy_key")
        if isinstance(preview_key, str):
            validate_preview_object(self.objects, preview_key)
        if isinstance(proxy_key, str):
            validate_proxy_object(self.objects, proxy_key, media_type)
        file_hash = self.objects.sha256(asset_key)
        declared = normalized.get("file_hash")
        if isinstance(declared, str) and declared != file_hash:
            raise CubbyError(
                "INVALID_ARGUMENT",
                "file_hash 与上传对象不一致",
                hint="重新计算文件 SHA-256 后重试",
                details={
                    "reason": "hash_mismatch",
                    "guide": "ingest",
                    "errors": [
                        field_error("file_hash", "invalid", "file_hash 与对象实际 SHA-256 不一致", "重新计算后重试")
                    ],
                },
            )
        return mime, size_bytes, file_hash

    def _build_technical(
        self, normalized: Mapping[str, Any], mime: str, size_bytes: int, asset_key: str, mime_source: str
    ) -> dict[str, Any]:
        media_type = str(normalized["media_type"])
        source = normalized.get("source_filename") or Path(asset_key).name
        technical: dict[str, Any] = {
            "mime": mime,
            "size_bytes": size_bytes,
            "source_filename": str(source),
        }
        if media_type == "image":
            data = self.objects.read_bytes(asset_key)
            width, height = image_dimensions(data, mime_source)
            technical["width"] = width
            technical["height"] = height
        elif media_type == "video":
            supplied = dict(cast(Mapping[str, Any], normalized["technical"]))
            technical.update(
                {"duration": supplied["duration"], "width": supplied["width"], "height": supplied["height"]}
            )
        else:
            supplied = dict(cast(Mapping[str, Any], normalized["technical"]))
            technical["duration"] = supplied["duration"]
        return technical

    def _new_asset_row(
        self,
        conn: sqlite3.Connection,
        principal: Principal,
        normalized: Mapping[str, Any],
        mime: str,
        size_bytes: int,
        file_hash: str,
    ) -> AssetRow:
        asset_id = generate_asset_id()
        while get_asset_row(conn, asset_id) is not None:
            asset_id = generate_asset_id()
        stamp = utc_now_iso()
        technical = self._build_technical(normalized, mime, size_bytes, str(normalized["asset_key"]), mime)
        return AssetRow(
            asset_id=asset_id,
            asset_key=str(normalized["asset_key"]),
            file_hash=file_hash,
            media_type=str(normalized["media_type"]),
            category=str(normalized["category"]),
            caption=str(normalized["caption"]),
            description=str(normalized["description"]),
            extra_keywords=list(cast(list[str], normalized["extra_keywords"])),
            attributes=dict(cast(dict[str, Any], normalized["attributes"])),
            transcript=str(normalized["transcript"]),
            technical=technical,
            preview_key=cast(str | None, normalized["preview_key"]),
            proxy_key=cast(str | None, normalized["proxy_key"]),
            status="active",
            revision=1,
            owner=principal.actor,
            batch_id=str(normalized["batch_id"]),
            created_at=stamp,
            updated_at=stamp,
            archived_at=None,
        )

    def _insert_new_asset(
        self,
        conn: sqlite3.Connection,
        principal: Principal,
        normalized: Mapping[str, Any],
        mime: str,
        size_bytes: int,
        file_hash: str,
    ) -> AssetRow:
        if get_asset_by_key(conn, str(normalized["asset_key"])) is not None:
            raise CubbyError(
                "CONFLICT",
                "asset_key 已存在",
                hint="该对象 key 已被其他资产使用",
                details={"reason": "asset_key_exists"},
            )
        row = self._new_asset_row(conn, principal, normalized, mime, size_bytes, file_hash)
        tags = list(cast(list[str], normalized["tags"]))
        insert_asset_row(conn, row)
        replace_asset_tags(conn, row.asset_id, tags, created_at=row.created_at)
        insert_fts_row(conn, row, tags)
        record_audit(
            conn,
            actor=principal.actor,
            action="asset.create",
            asset_id=row.asset_id,
            detail={"media_type": row.media_type, "asset_key": row.asset_key, "owner": row.owner},
            ts=row.created_at,
        )
        record_usage(
            conn,
            "ingest",
            asset_id=row.asset_id,
            actor=principal.actor,
            meta={"media_type": row.media_type},
            ts=row.created_at,
        )
        return row

    def _unreferenced_upload_keys(
        self, conn: sqlite3.Connection, existing: AssetRow, candidates: list[str | None]
    ) -> list[str]:
        existing_keys = {existing.asset_key, existing.preview_key, existing.proxy_key}
        deletable: list[str] = []
        seen: set[str] = set()
        for key in candidates:
            if not key or key in seen or key in existing_keys:
                continue
            seen.add(key)
            if find_referencing_asset_id(conn, key) is None:
                deletable.append(key)
        return deletable

    def _cleanup_objects(self, keys: list[str]) -> list[str]:
        notes: list[str] = []
        for key in keys:
            try:
                self.objects.delete(key)
            except CubbyError:
                _LOG.warning("对象清理失败 key=%s", key)
                if "cleanup_failed" not in notes:
                    notes.append("cleanup_failed")
        return notes

    def create_asset(self, principal: Principal, payload: Mapping[str, Any]) -> dict[str, Any]:
        require_write(principal)
        normalized = validate_asset_create(payload, self.config.validation)
        mime, size_bytes, file_hash = self._prepare_create(normalized)
        keys: list[str | None] = [
            cast(str, normalized["asset_key"]),
            cast(str | None, normalized["preview_key"]),
            cast(str | None, normalized["proxy_key"]),
        ]
        cleanup_keys: list[str] = []
        duplicate_asset: dict[str, Any] | None = None
        created: AssetRow | None = None
        with self._connection() as conn:
            with transaction(conn):
                existing = get_asset_by_hash(conn, file_hash)
                if existing is not None:
                    cleanup_keys = self._unreferenced_upload_keys(conn, existing, keys)
                    duplicate_asset = self._asset_payload(conn, existing)
                else:
                    created = self._insert_new_asset(conn, principal, normalized, mime, size_bytes, file_hash)
            if existing is not None:
                notes = ["duplicate_archived"] if existing.status == "archived" else []
                notes.extend(self._cleanup_objects(cleanup_keys))
                return duplicate_response(duplicate_asset or {}, notes=notes)
            tags = list(cast(list[str], normalized["tags"]))
            assert created is not None
            created_asset = asset_to_dict(created, tags, self.vectors.status_for(created.media_type))
            self.runtime.enqueue(created.asset_id)
            return create_response(created_asset)

    def _validate_category_transcript(self, media_type: str, values: Mapping[str, Any], touched: set[str]) -> None:
        errors: list[dict[str, str]] = []
        category = str(values["category"])
        transcript = str(values["transcript"])
        if "category" in touched and category not in _CATEGORIES[media_type]:
            errors.append(
                field_error("category", "enum", f"{media_type} 不接受该 category", f"使用 {_CATEGORIES[media_type]}")
            )
        if "transcript" in touched and media_type == "image" and transcript:
            errors.append(field_error("transcript", "invalid", "图片的 transcript 必须为空", "移除 transcript"))
        audio_voice = media_type == "audio" and category == "voice"
        if audio_voice and ("transcript" in touched or "category" in touched) and not transcript:
            errors.append(field_error("transcript", "required", "voice 音频必须提供 transcript", "补充逐字稿"))
        if errors:
            raise_invalid(errors, guide="ingest")

    def _validate_merged_refs(self, media_type: str, values: dict[str, Any], touched: set[str]) -> None:
        preview = values["preview_key"]
        proxy = values["proxy_key"]
        errors: list[dict[str, str]] = []
        if media_type == "image":
            if preview is not None:
                errors.append(field_error("preview_key", "invalid", "图片的 preview_key 必须为空", "移除 preview_key"))
            if proxy is not None:
                errors.append(field_error("proxy_key", "invalid", "图片的 proxy_key 必须为空", "移除 proxy_key"))
        if media_type == "video" and preview is None and "preview_key" in touched:
            errors.append(field_error("preview_key", "required", "视频必须提供 preview_key", "上传封面后重试"))
        if errors:
            raise_invalid(errors, guide="ingest")
        if "preview_key" in touched and isinstance(preview, str):
            validate_preview_object(self.objects, preview)
        if "proxy_key" in touched and isinstance(proxy, str):
            validate_proxy_object(self.objects, proxy, media_type)

    def _merged_values(
        self, row: AssetRow, patch: Mapping[str, Any], existing_tags: list[str]
    ) -> tuple[dict[str, Any], list[str]]:
        touched = set(patch)
        tags = list(cast(list[str], patch["tags"])) if "tags" in patch else list(existing_tags)
        values: dict[str, Any] = {
            "category": patch.get("category", row.category),
            "caption": patch.get("caption", row.caption),
            "description": patch.get("description", row.description),
            "extra_keywords": list(cast(list[str], patch["extra_keywords"]))
            if "extra_keywords" in patch
            else list(row.extra_keywords),
            "attributes": patch.get("attributes", row.attributes),
            "transcript": patch.get("transcript", row.transcript),
            "batch_id": patch.get("batch_id", row.batch_id),
            "preview_key": patch.get("preview_key", row.preview_key) if "preview_key" in patch else row.preview_key,
            "proxy_key": patch.get("proxy_key", row.proxy_key) if "proxy_key" in patch else row.proxy_key,
        }
        if "tags" in patch and "extra_keywords" not in patch and tags != existing_tags:
            values["extra_keywords"] = normalize_keywords(row.extra_keywords, tags)
        if "category" in touched and row.media_type == "video" and values["category"] == "":
            values["category"] = "clip"
        self._validate_category_transcript(row.media_type, values, touched)
        self._validate_merged_refs(row.media_type, values, touched)
        return values, tags

    def _changed_fields(
        self, row: AssetRow, values: Mapping[str, Any], existing_tags: list[str], tags: list[str]
    ) -> dict[str, object]:
        old_values: dict[str, Any] = {
            "category": row.category,
            "caption": row.caption,
            "description": row.description,
            "extra_keywords": row.extra_keywords,
            "attributes": row.attributes,
            "transcript": row.transcript,
            "batch_id": row.batch_id,
            "preview_key": row.preview_key,
            "proxy_key": row.proxy_key,
        }
        changes: dict[str, object] = {field: old for field, old in old_values.items() if values[field] != old}
        if tags != existing_tags:
            changes["tags"] = existing_tags
        return changes

    def _row_with_values(self, row: AssetRow, values: Mapping[str, Any], updated_at: str) -> AssetRow:
        return AssetRow(
            asset_id=row.asset_id,
            asset_key=row.asset_key,
            file_hash=row.file_hash,
            media_type=row.media_type,
            category=str(values["category"]),
            caption=str(values["caption"]),
            description=str(values["description"]),
            extra_keywords=list(cast(list[str], values["extra_keywords"])),
            attributes=dict(cast(dict[str, Any], values["attributes"])),
            transcript=str(values["transcript"]),
            technical=row.technical,
            preview_key=cast(str | None, values["preview_key"]),
            proxy_key=cast(str | None, values["proxy_key"]),
            status=row.status,
            revision=row.revision + 1,
            owner=row.owner,
            batch_id=str(values["batch_id"]),
            created_at=row.created_at,
            updated_at=updated_at,
            archived_at=row.archived_at,
        )

    def _invalidate_for_update(
        self,
        conn: sqlite3.Connection,
        row: AssetRow,
        updated: AssetRow,
        existing_tags: list[str],
        tags: list[str],
    ) -> list[str]:
        invalidated: list[str] = []
        if compose_text(self._compose_values(row), existing_tags) != compose_text(self._compose_values(updated), tags):
            delete_embedding(conn, row.asset_id, "text")
            clear_failure(conn, row.asset_id, "text")
            invalidated.append("text")
        if row.media_type == "video" and row.preview_key != updated.preview_key:
            delete_embedding(conn, row.asset_id, "image")
            clear_failure(conn, row.asset_id, "image")
            invalidated.append("image")
        return invalidated

    def update_asset(self, principal: Principal, asset_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        invalidated: list[str] = []
        stale_keys: list[str] = []
        result: dict[str, Any] | None = None
        with self._connection() as conn:
            with transaction(conn):
                row = self._require_row(conn, asset_id)
                require_asset_owner(principal, row.owner)
                existing_tags = get_asset_tags(conn, asset_id)
                patch = validate_asset_patch(payload, self.config.validation, existing_tags=existing_tags)
                if_revision = patch.pop("if_revision", None)
                if if_revision is not None and if_revision != row.revision:
                    raise _revision_conflict(row.revision)
                if not patch:
                    return self._asset_payload(conn, row)
                values, tags = self._merged_values(row, patch, existing_tags)
                changes = self._changed_fields(row, values, existing_tags, tags)
                if not changes:
                    return self._asset_payload(conn, row)
                updated = self._row_with_values(row, values, utc_now_iso())
                if not update_asset_row(conn, updated):
                    raise CubbyError("NOT_FOUND", "资产不存在", details={"asset_id": asset_id})
                if "tags" in changes:
                    replace_asset_tags(conn, asset_id, tags)
                rebuild_fts_row(conn, updated, tags)
                record_audit(
                    conn,
                    actor=principal.actor,
                    action="asset.update",
                    asset_id=asset_id,
                    detail=update_audit_detail(changes),
                )
                invalidated = self._invalidate_for_update(conn, row, updated, existing_tags, tags)
                stale_keys = self._unreferenced_upload_keys(conn, updated, [row.preview_key, row.proxy_key])
                status = self._status_from_presence(updated, self._presence(conn, asset_id))
                result = asset_to_dict(updated, tags, status)
            if stale_keys:
                self._cleanup_objects(stale_keys)
            if invalidated:
                for modality in invalidated:
                    self.runtime.invalidate(modality)
                self.runtime.enqueue(asset_id)
        assert result is not None
        return result

    def archive_asset(self, principal: Principal, asset_id: str) -> dict[str, Any]:
        with self._connection() as conn, transaction(conn):
            row = self._require_row(conn, asset_id)
            require_asset_owner(principal, row.owner)
            if row.status == "archived":
                return self._asset_payload(conn, row)
            stamp = utc_now_iso()
            updated = replace(row, status="archived", archived_at=stamp, revision=row.revision + 1, updated_at=stamp)
            update_asset_row(conn, updated)
            record_audit(
                conn,
                actor=principal.actor,
                action="asset.archive",
                asset_id=asset_id,
                detail={"from": "active", "to": "archived"},
                ts=stamp,
            )
            return self._asset_payload(conn, updated)

    def restore_asset(self, principal: Principal, asset_id: str) -> dict[str, Any]:
        with self._connection() as conn, transaction(conn):
            row = self._require_row(conn, asset_id)
            require_asset_owner(principal, row.owner)
            if row.status != "archived":
                _inline_invalid("status", "invalid", "仅归档资产可恢复", "先归档该资产")
            stamp = utc_now_iso()
            updated = replace(row, status="active", archived_at=None, revision=row.revision + 1, updated_at=stamp)
            update_asset_row(conn, updated)
            record_audit(
                conn,
                actor=principal.actor,
                action="asset.restore",
                asset_id=asset_id,
                detail={"from": "archived", "to": "active"},
                ts=stamp,
            )
            return self._asset_payload(conn, updated)

    def purge_asset(self, principal: Principal, asset_id: str, confirm_asset_id: object) -> dict[str, Any]:
        require_host(principal)
        if not isinstance(confirm_asset_id, str) or confirm_asset_id != asset_id:
            _inline_invalid("confirm_asset_id", "invalid", "确认 ID 与资产不匹配", "传入 confirm_asset_id=asset_id")
        with self._connection() as conn, transaction(conn):
            row = self._require_row(conn, asset_id)
            if row.status != "archived":
                _inline_invalid("status", "invalid", "彻底删除前必须先归档资产", "先调用 archive_asset")
            delete_fts_row(conn, asset_id)
            delete_asset_row(conn, asset_id)
            clear_asset_failures(conn, asset_id)
            record_audit(
                conn,
                actor=principal.actor,
                action="asset.purge",
                asset_id=asset_id,
                detail={
                    "asset_id": row.asset_id,
                    "media_type": row.media_type,
                    "caption": row.caption,
                    "file_hash": row.file_hash,
                },
            )
        self.runtime.invalidate()
        keys = [key for key in dict.fromkeys([row.asset_key, row.preview_key, row.proxy_key]) if key]
        warnings: list[str] = []
        deleted: list[str] = []
        with self._connection() as conn:
            for key in keys:
                referenced = find_referencing_asset_id(conn, key)
                if referenced is not None:
                    continue
                try:
                    self.objects.delete(key)
                    deleted.append(key)
                except CubbyError:
                    warnings.append(f"对象删除失败：{key}")
        return {"ok": True, "asset_id": asset_id, "deleted_objects": deleted, "warnings": warnings}
