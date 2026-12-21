"""评测运行库准备：合成 fixture 入库、真实库只读副本、素材元数据读取。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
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
    if destination.is_symlink() or destination.is_file():
        destination.unlink()
    elif destination.exists():
        shutil.rmtree(destination, ignore_errors=True)
    try:
        os.symlink(source, destination, target_is_directory=True)
    except OSError:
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
