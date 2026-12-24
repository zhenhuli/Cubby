"""评测运行库准备：合成 fixture 入库、真实库只读副本、素材元数据读取。"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cubby_library.errors import CubbyError
from scripts.eval_kit.fixture_data import (
    AUDIO_SPECS,
    DEFAULT_DESCRIPTION,
    IMAGE_SPECS,
    VIDEO_SPECS,
    render_image_png,
)


def ensure_models_dir(models_from: Path) -> None:
    if not models_from.is_dir():
        raise FileNotFoundError(f"模型目录不存在：{models_from}")


def _link_or_copy_dir(source: Path, destination: Path) -> None:
    """始终实体复制模型目录（D-100：禁止 symlink/junction，避免临时目录清理沿链接误删源模型）。"""
    if destination.is_symlink() or destination.is_file():
        destination.unlink()
    elif destination.exists():
        shutil.rmtree(destination, ignore_errors=True)
    shutil.copytree(source, destination)


def prepare_home_config(
    home: Path,
    models_from: Path,
    *,
    text_model: str | None = None,
    image_model: str | None = None,
) -> dict[str, str]:
    """写入临时 home 配置并链接/复制模型，不触碰任何正式数据；返回实际模型名。"""
    from cubby_library.config import load_config
    from cubby_library.embedding.model_cards import missing_files, resolve_card
    from cubby_library.embedding.provider import image_model_name, text_model_name

    (home / "config").mkdir(parents=True, exist_ok=True)
    (home / "data").mkdir(parents=True, exist_ok=True)
    (home / "models").mkdir(parents=True, exist_ok=True)
    vector: dict[str, object] = {"mode": "on"}
    if text_model:
        vector["text_model"] = text_model
    if image_model:
        vector["image_model"] = image_model
    (home / "config" / "cubby.json").write_text(
        json.dumps({"server": {"open_browser": False}, "vector": vector}, ensure_ascii=False),
        encoding="utf-8",
    )
    config = load_config(home, env={})
    configured_names = {"text": text_model_name(config), "image": image_model_name(config)}
    for kind, name in configured_names.items():
        source = models_from / name
        try:
            card = resolve_card(name, source)
        except CubbyError as exc:
            raise FileNotFoundError(f"模型目录不可用：{source}（{exc.message}）") from exc
        if card.modality != kind:
            raise FileNotFoundError(f"模型卡模态（{card.modality}）与配置（{kind}）不一致：{source}")
        missing = missing_files(card, source)
        if missing:
            raise FileNotFoundError(f"缺少模型目录或文件：{source}（缺失 {', '.join(missing)}）")
        _link_or_copy_dir(source, home / "models" / name)
    return configured_names


def insert_fixture_assets(ctx: Any, store: Any, principal: Any) -> dict[str, str]:
    """把合成图片/视频/音频写入临时库，返回逻辑 key -> asset_id。"""
    key_to_id: dict[str, str] = {}
    for index, spec in enumerate(IMAGE_SPECS):
        key, caption, tags, extra, attrs, color, shape, extra_desc = spec
        data = render_image_png(shape, color)
        object_key = f"images/2026/12/{index + 1:012x}.png"
        store.write_bytes(object_key, data)
        payload: dict[str, Any] = {
            "asset_key": object_key,
            "media_type": "image",
            "category": "",
            "caption": caption,
            "description": f"{caption}。{DEFAULT_DESCRIPTION}{extra_desc}",
            "tags": tags,
            "extra_keywords": extra,
            "attributes": attrs,
            "transcript": "",
            "file_hash": hashlib.sha256(data).hexdigest(),
        }
        created = ctx.services.assets.create_asset(principal, payload)
        key_to_id[key] = str(created["asset"]["asset_id"])
    for index, spec in enumerate(VIDEO_SPECS):
        key, caption, category, tags, extra, attrs, extra_desc, color, shape, duration = spec
        preview = render_image_png(shape, color)
        preview_key = f"previews/2026/12/{index + 1:012x}.png"
        store.write_bytes(preview_key, preview)
        video_key = f"videos/2026/12/{index + 1:012x}.mp4"
        video_bytes = b"\x00\x00\x00\x18ftypmp42" + key.encode("utf-8")
        store.write_bytes(video_key, video_bytes)
        payload = {
            "asset_key": video_key,
            "media_type": "video",
            "category": category,
            "caption": caption,
            "description": f"{caption}。{DEFAULT_DESCRIPTION}{extra_desc}",
            "tags": tags,
            "extra_keywords": extra,
            "attributes": attrs,
            "transcript": "",
            "preview_key": preview_key,
            "technical": {"duration": duration, "width": 1280, "height": 720},
            "file_hash": hashlib.sha256(video_bytes).hexdigest(),
        }
        created = ctx.services.assets.create_asset(principal, payload)
        key_to_id[key] = str(created["asset"]["asset_id"])
    for index, spec in enumerate(AUDIO_SPECS):
        key, caption, category, tags, extra, attrs, extra_desc, duration = spec
        data = b"ID3" + bytes(range(64)) + key.encode("utf-8")
        object_key = f"audios/2026/12/{index + 1:012x}.mp3"
        store.write_bytes(object_key, data)
        payload = {
            "asset_key": object_key,
            "media_type": "audio",
            "category": category,
            "caption": caption,
            "description": f"{caption}。{DEFAULT_DESCRIPTION}{extra_desc}",
            "tags": tags,
            "extra_keywords": extra,
            "attributes": attrs,
            "transcript": "清晨的第一缕阳光越过山脊，海面上泛起金色的波纹。" if category == "voice" else "",
            "technical": {"duration": duration},
            "file_hash": hashlib.sha256(data).hexdigest(),
        }
        created = ctx.services.assets.create_asset(principal, payload)
        key_to_id[key] = str(created["asset"]["asset_id"])
    return key_to_id


def fixture_metadata() -> dict[str, dict[str, Any]]:
    """fixture 素材的逻辑 key 元数据（用于自检、泄漏检测与引用解析）。"""
    result: dict[str, dict[str, Any]] = {}
    for key, caption, tags, extra, attrs, _color, _shape, extra_desc in IMAGE_SPECS:
        result[key] = {
            "asset_id": key,
            "media_type": "image",
            "category": "",
            "status": "active",
            "caption": caption,
            "description": f"{caption}。{DEFAULT_DESCRIPTION}{extra_desc}",
            "tags": list(tags),
            "extra_keywords": list(extra),
            "attributes": dict(attrs),
            "transcript": "",
            "technical": {},
        }
    for key, caption, category, tags, extra, attrs, extra_desc, _color, _shape, duration in VIDEO_SPECS:
        result[key] = {
            "asset_id": key,
            "media_type": "video",
            "category": category,
            "status": "active",
            "caption": caption,
            "description": f"{caption}。{DEFAULT_DESCRIPTION}{extra_desc}",
            "tags": list(tags),
            "extra_keywords": list(extra),
            "attributes": dict(attrs),
            "transcript": "",
            "technical": {"duration": duration, "width": 1280, "height": 720},
        }
    for key, caption, category, tags, extra, attrs, extra_desc, duration in AUDIO_SPECS:
        result[key] = {
            "asset_id": key,
            "media_type": "audio",
            "category": category,
            "status": "active",
            "caption": caption,
            "description": f"{caption}。{DEFAULT_DESCRIPTION}{extra_desc}",
            "tags": list(tags),
            "extra_keywords": list(extra),
            "attributes": dict(attrs),
            "transcript": "清晨的第一缕阳光越过山脊，海面上泛起金色的波纹。" if category == "voice" else "",
            "technical": {"duration": duration},
        }
    return result


def fixture_signature() -> str:
    meta = fixture_metadata()
    payload = json.dumps(meta, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def read_library_metadata(db_path: Path) -> dict[str, dict[str, Any]]:
    """只读读取库内全部资产元数据（含归档资产），供自检和失败归因。"""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT asset_id, media_type, category, caption, description, extra_keywords_json, "
            "attributes_json, transcript, technical_json, status, updated_at, revision FROM assets"
        ).fetchall()
        tags_rows = conn.execute("SELECT asset_id, tag FROM asset_tags").fetchall()
    finally:
        conn.close()
    tags_map: dict[str, list[str]] = {}
    for row in tags_rows:
        tags_map.setdefault(str(row["asset_id"]), []).append(str(row["tag"]))
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        asset_id = str(row["asset_id"])
        result[asset_id] = {
            "asset_id": asset_id,
            "media_type": str(row["media_type"]),
            "category": str(row["category"]),
            "status": str(row["status"]),
            "caption": str(row["caption"]),
            "description": str(row["description"]),
            "tags": tags_map.get(asset_id, []),
            "extra_keywords": json.loads(str(row["extra_keywords_json"])),
            "attributes": json.loads(str(row["attributes_json"])),
            "transcript": str(row["transcript"]),
            "technical": json.loads(str(row["technical_json"])),
            "updated_at": str(row["updated_at"]),
            "revision": int(row["revision"]),
        }
    return result


def library_signature(metadata: dict[str, dict[str, Any]]) -> str:
    stable = {
        asset_id: (meta["media_type"], meta["category"], meta["status"], meta.get("revision"), meta.get("updated_at"))
        for asset_id, meta in metadata.items()
    }
    return hashlib.sha256(json.dumps(stable, sort_keys=True).encode("utf-8")).hexdigest()


def export_tagging_actual(
    metadata: dict[str, dict[str, Any]], key_to_id: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """把库内元数据导出为打标评测的 actual JSONL 行。"""
    alias_to_ref = {asset_id: ref for ref, asset_id in (key_to_id or {}).items()}
    rows: list[dict[str, Any]] = []
    for asset_id in sorted(metadata):
        meta = metadata[asset_id]
        rows.append(
            {
                "case_id": alias_to_ref.get(asset_id, asset_id),
                "asset_id": asset_id,
                "caption": meta["caption"],
                "description": meta["description"],
                "tags": list(meta["tags"]),
                "extra_keywords": list(meta["extra_keywords"]),
                "attributes": dict(meta["attributes"]),
                "category": meta["category"],
                "transcript": meta["transcript"],
            }
        )
    return rows


def backup_sqlite_snapshot(source_db: Path, dest_db: Path) -> None:
    """用 SQLite backup API 从只读源连接复制一致性快照（WAL 未 checkpoint 数据不丢），不修改源库。"""
    dest_db.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"file:{source_db}?mode=ro", uri=True)
    try:
        target = sqlite3.connect(dest_db)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def count_hard_filtered_assets(db_path: Path, filters: Mapping[str, Any]) -> int:
    """用生产 normalize_filters + candidate_filter_sql 计算硬过滤 SQL 精确总数（不带文本相关性门槛）。"""
    from cubby_library.services.search_filters import filter_args, normalize_filters
    from cubby_library.storage.assets import candidate_filter_sql
    from cubby_library.storage.db import connect

    normalized = normalize_filters(dict(filters))
    where_sql, params = candidate_filter_sql(**filter_args(normalized))
    conn = connect(db_path)
    try:
        row = conn.execute(f"SELECT COUNT(*) FROM assets WHERE {where_sql}", params).fetchone()
        return int(row[0]) if row is not None else 0
    finally:
        conn.close()


def _sync_missing_vectors(ctx: Any, source_objects_root: Path | None) -> None:
    from cubby_library.storage.objects import ObjectStore

    worker = ctx.services.vectors.worker
    original_objects = worker.objects
    try:
        if source_objects_root is not None and Path(source_objects_root).is_dir():
            # 仅从来源 objects 只读读取图片字节，写入目标是临时 home 的数据库；不建目录链接、不起后台线程。
            worker.objects = ObjectStore(Path(source_objects_root))
        worker._scan_pending()
    finally:
        worker.objects = original_objects
    ctx.services.vectors.invalidate()


def _model_vector_coverage(
    conn: sqlite3.Connection, encoder: Any, modality: str, view: str = "full"
) -> tuple[int, int]:
    from cubby_library.embedding.compose import image_source_hash, image_source_key
    from cubby_library.embedding.encoders import encoder_hash_key
    from cubby_library.embedding.views import compose_view_texts, view_text_hash
    from cubby_library.storage.assets import get_asset_row, get_asset_tags
    from cubby_library.storage.embeddings import get_embedding_meta

    ready = 0
    total = 0
    hash_key = encoder_hash_key(encoder)
    active_ids = [str(row[0]) for row in conn.execute("SELECT asset_id FROM assets WHERE status='active'").fetchall()]
    for asset_id in active_ids:
        row = get_asset_row(conn, asset_id)
        if row is None:
            continue
        if modality == "text":
            values = {
                "media_type": row.media_type,
                "category": row.category,
                "caption": row.caption,
                "description": row.description,
                "extra_keywords": row.extra_keywords,
                "attributes": row.attributes,
                "transcript": row.transcript,
            }
            view_text = compose_view_texts(values, get_asset_tags(conn, asset_id)).get(view, "")
            if not view_text:
                continue
            digest = view_text_hash(hash_key, view, view_text)
            target_view = view
        else:
            if row.media_type == "audio":
                continue
            source_key = image_source_key(row.media_type, row.asset_key, row.preview_key)
            if source_key is None:
                continue
            digest = image_source_hash(hash_key, source_key)
            target_view = "full"
        total += 1
        meta = get_embedding_meta(conn, asset_id, modality, model=encoder.model_name, view=target_view)
        if _meta_fresh(meta, encoder.model_name, digest):
            ready += 1
    return ready, total


def _meta_fresh(meta: tuple[str, int, str, int] | None, model: str, digest: str) -> bool:
    if meta is None:
        return False
    return meta[0] == model and meta[2] == digest and meta[1] > 0 and meta[3] == meta[1] * 4


def ensure_selected_vectors_ready(
    ctx: Any,
    *,
    source_objects_root: Path | None = None,
    min_coverage: float = 0.995,
    check_multiview: bool | None = None,
) -> dict[str, Any]:
    """同步补齐所选模型向量并校验新鲜度覆盖率，未达标直接抛 RuntimeError，拒绝空矩阵冒充模型评测。"""
    from cubby_library.embedding.views import TEXT_EXTRA_VIEWS
    from cubby_library.retrieval import constants as retr_constants
    from cubby_library.storage.db import connect

    _sync_missing_vectors(ctx, source_objects_root)
    provider = ctx.services.vectors.provider
    text_encoder = provider.text_encoder()
    image_encoder = provider.image_encoder()
    if text_encoder is None or image_encoder is None:
        raise RuntimeError("所选文本或图像模型编码器不可用，无法保证向量路评测有效性")
    use_multiview = retr_constants.MULTIVIEW_ENABLED if check_multiview is None else bool(check_multiview)

    conn = connect(ctx.db_path)
    try:
        conn.row_factory = sqlite3.Row
        text_ready, text_total = _model_vector_coverage(conn, text_encoder, "text")
        visual_ready, visual_total = _model_vector_coverage(conn, image_encoder, "image")
        extra_view_cov: dict[str, tuple[int, int, float]] = {}
        if use_multiview:
            for view in TEXT_EXTRA_VIEWS:
                v_ready, v_total = _model_vector_coverage(conn, text_encoder, "text", view=view)
                extra_view_cov[view] = (v_ready, v_total, v_ready / v_total if v_total else 1.0)
        model_names = [text_encoder.model_name, image_encoder.model_name]
        fail_rows = conn.execute(
            "SELECT modality, model, COUNT(*) AS c FROM vector_failures WHERE model IN (?, ?) GROUP BY modality, model",
            model_names,
        ).fetchall()
    finally:
        conn.close()
    failures = {f"{row['modality']}:{row['model']}": int(row["c"]) for row in fail_rows}
    text_cov = text_ready / text_total if text_total else 1.0
    visual_cov = visual_ready / visual_total if visual_total else 1.0
    view_summary = {
        view: {"ready": r, "total": t, "coverage": round(c, 6)} for view, (r, t, c) in extra_view_cov.items()
    }
    summary = {
        "text_model": text_encoder.model_name,
        "image_model": image_encoder.model_name,
        "text_ready": text_ready,
        "text_total": text_total,
        "text_coverage": round(text_cov, 6),
        "visual_ready": visual_ready,
        "visual_total": visual_total,
        "visual_coverage": round(visual_cov, 6),
        "text_view_coverage": view_summary,
        "model_failures": failures,
        "min_coverage": min_coverage,
    }
    extra_low = [
        f"{view} {cov:.2%}（{r}/{t}）"
        for view, (r, t, cov) in extra_view_cov.items()
        if t > 0 and cov < min_coverage - 1e-9
    ]
    if text_cov < min_coverage - 1e-9 or visual_cov < min_coverage - 1e-9 or extra_low:
        raise RuntimeError(
            "评测向量未就绪：文本新鲜向量覆盖率 "
            f"{text_cov:.2%}（{text_ready}/{text_total}），视觉 {visual_cov:.2%}（{visual_ready}/{visual_total}），"
            f"阈值 {min_coverage:.2%}；非主视图不足项 {extra_low or '无'}；当前模型编码失败记录 {failures or '无'}。"
            "请确认来源 data/objects 原图可读且模型文件完整；拒绝在向量未就绪时按纯词法冒充语义评测。"
        )
    return summary
