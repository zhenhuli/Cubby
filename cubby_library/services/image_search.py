"""传图搜图服务：查询图片用图像模型视觉塔编码后与库内图像向量做余弦检索（D-095）。"""

from __future__ import annotations

import io
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image, UnidentifiedImageError

from cubby_library.auth.principal import Principal
from cubby_library.config import Config
from cubby_library.embedding.encoders import ImageEncoder
from cubby_library.embedding.provider import VectorStates, image_model_name, text_model_name
from cubby_library.embedding.worker import VectorRuntime
from cubby_library.errors import CubbyError
from cubby_library.retrieval.features import clamp01
from cubby_library.retrieval.gate import image_query_relevance_floor, image_scene_relevance_floor
from cubby_library.services.asset_helpers import asset_to_dict
from cubby_library.services.search_filters import filter_args, is_default_filter, normalize_filters
from cubby_library.storage.assets import (
    AssetRow,
    list_candidate_ids,
    list_non_active_ids,
    load_assets_by_ids,
    load_tags_for_assets,
)
from cubby_library.storage.db import connect, transaction
from cubby_library.storage.embeddings import VectorPresence, load_presence_for_assets
from cubby_library.storage.object_keys import mime_for_object_key, validate_preview_key
from cubby_library.storage.objects import ObjectStore
from cubby_library.storage.usage import record_usage
from cubby_library.validation.common import field_error, raise_invalid

FloatArray = NDArray[np.float32]
IMAGE_QUERY_MAX_BYTES = 10 * 1024 * 1024
IMAGE_QUERY_MAX_PIXELS = 40_000_000
IMAGE_QUERY_MIMES = frozenset({"image/jpeg", "image/png", "image/webp"})
_FORMAT_MIMES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
_MATCH_MODES = frozenset({"similar_scene", "near_duplicate"})
_EXTRA_UNSUPPORTED_KEYS = ("query_variants", "exclude_terms", "exclude_asset_ids")

_HINTS: dict[str, str] = {
    "unavailable": "图像模型当前不可用，补齐后可启用传图搜图（cubby models pull image）",
    "encode_failed": "查询图片编码失败，请检查图像模型状态（cubby models pull image）后重试",
    "audio": "音频不参与传图搜图，请切换为图片或视频素材后重试",
    "no_candidates": "当前筛选条件下没有可比较的图片或视频素材，可放宽筛选条件后重试",
    "no_vectors": "筛选范围内还没有可比较的图片或视频封面向量，请等待向量处理完成或执行重算后重试",
    "no_match": "未找到画面相似的素材，可放宽筛选条件或换一张更清晰的查询图片重试",
    "no_match_scene": "未找到画面相似或同场景的素材，可放宽筛选条件或换一张参考图重试",
}


def validate_image_match_params(payload: Mapping[str, Any]) -> str:
    """校验传图搜图 match_mode 与禁用的文本扩展参数（D-102），返回生效的 match_mode。"""
    mode = payload.get("match_mode", "similar_scene")
    if not isinstance(mode, str) or mode not in _MATCH_MODES:
        raise_invalid(
            [
                field_error(
                    "match_mode",
                    "enum",
                    "match_mode 必须是 similar_scene 或 near_duplicate",
                    "使用 similar_scene（默认，同场景）或 near_duplicate（近似同款）",
                )
            ],
            guide="search",
        )
    for key in _EXTRA_UNSUPPORTED_KEYS:
        if payload.get(key) not in (None, "", []):
            raise_invalid(
                [field_error(key, "unknown_key", f"传图搜图不支持 {key} 参数", f"移除 {key} 参数")],
                guide="search",
            )
    return mode


def _unsupported(message: str, hint: str) -> CubbyError:
    return CubbyError("UNSUPPORTED_MEDIA", message, hint=hint)


def decode_query_image(data: bytes, mime: str) -> Image.Image:
    """解码查询图片并返回 RGB 图像；检查类型/格式/像素上限，不写任何文件。"""
    normalized = mime.split(";", 1)[0].strip().lower()
    if normalized not in IMAGE_QUERY_MIMES:
        raise _unsupported("传图搜图仅支持 JPEG/PNG/WebP 图片", "使用 image/jpeg、image/png 或 image/webp 请求")
    if not data:
        raise_invalid([field_error("image", "required", "请求体不能为空", "上传 JPEG/PNG/WebP 图片")], guide="search")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if _FORMAT_MIMES.get(str(image.format)) != normalized:
                raise _unsupported("图片实际格式与 Content-Type 不一致", "按图片真实格式设置 Content-Type")
            width, height = image.size
            if width < 1 or height < 1:
                raise _unsupported("图片尺寸非法", "上传有效尺寸的图片")
            if width * height > IMAGE_QUERY_MAX_PIXELS:
                raise _unsupported(
                    "查询图片像素过大",
                    f"缩小到 {IMAGE_QUERY_MAX_PIXELS // 1_000_000} 百万像素以内后重试",
                )
            image.load()
            return image.convert("RGB")
    except CubbyError:
        raise
    except Image.DecompressionBombError as exc:
        raise _unsupported("查询图片像素过大", "缩小查询图片后重试") from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise _unsupported("图片解码失败", "上传有效的 JPEG/PNG/WebP 图片") from exc


def _encode_query_vector(encoder: ImageEncoder, image: Image.Image) -> FloatArray:
    matrix = encoder.encode_images([image])
    if matrix.ndim != 2 or matrix.shape[0] < 1:
        raise ValueError("查询图片编码为空")
    vector = np.asarray(matrix[0], dtype=np.float32)
    if vector.ndim != 1 or not bool(np.all(np.isfinite(vector))):
        raise ValueError("查询图片向量非法")
    norm = float(np.linalg.norm(vector))
    if norm <= 1e-12:
        raise ValueError("查询图片向量为零")
    return (vector / norm).astype(np.float32)


class ImageSearchService:
    """传图搜图：单路图像视觉相似度，固定相似度降序，硬过滤与文本检索一致。"""

    def __init__(
        self,
        *,
        config: Config,
        db_path: Path,
        home: Path,
        objects_root: Path,
        runtime: VectorRuntime,
    ) -> None:
        self.config = config
        self.db_path = db_path
        self.home = home
        self.objects = ObjectStore(objects_root)
        self.runtime = runtime
        self.provider = runtime.provider
        self.cache = runtime.cache
        self.vectors = VectorStates(home, config, provider=self.provider)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def _item_status(self, row: AssetRow, presence: VectorPresence) -> dict[str, str]:
        has_text, has_image, text_failed, image_failed = presence.flags(row.asset_id)
        return self.vectors.status_for(
            row.media_type,
            has_text=has_text,
            has_image=has_image,
            text_failed=text_failed,
            image_failed=image_failed,
        )

    def _empty(self, filters: Mapping[str, Any], notes: list[str] | None, reason: str) -> dict[str, Any]:
        hint_key = reason
        if reason == "no_match" and filters.get("match_mode", "similar_scene") == "similar_scene":
            hint_key = "no_match_scene"
        return {
            "items": [],
            "total": 0,
            "limit": int(filters["limit"]),
            "offset": int(filters["offset"]),
            "notes": list(notes or []),
            "zero_hit": True,
            "hint": _HINTS[hint_key],
            "weak_items": [],
        }

    def _record(self, conn: sqlite3.Connection, principal: Principal, result: Mapping[str, Any]) -> None:
        with transaction(conn):
            record_usage(
                conn,
                "search",
                query=None,
                actor=principal.actor,
                meta={"mode": "image", "total": result["total"]},
            )

    def _candidate_scope(
        self, conn: sqlite3.Connection, args: Mapping[str, Any]
    ) -> tuple[set[str] | None, set[str] | None]:
        if is_default_filter(args):
            return None, set(list_non_active_ids(conn))
        return set(list_candidate_ids(conn, **args)), None

    def _page_items(self, conn: sqlite3.Connection, page_scores: Sequence[tuple[str, float]]) -> list[dict[str, Any]]:
        rows_map = load_assets_by_ids(conn, [asset_id for asset_id, _score in page_scores])
        tags_map = load_tags_for_assets(conn, [asset_id for asset_id, _score in page_scores])
        presence = load_presence_for_assets(
            conn,
            [asset_id for asset_id, _score in page_scores],
            text_model=text_model_name(self.config),
            image_model=image_model_name(self.config),
        )
        items: list[dict[str, Any]] = []
        for asset_id, score in page_scores:
            row = rows_map.get(asset_id)
            if row is None:
                continue
            item = asset_to_dict(row, tags_map.get(asset_id, []), self._item_status(row, presence))
            item["match_reason"] = {
                "routes": ["visual"],
                "tags": [],
                "keywords": [],
                "fulltext_terms": [],
                "text_sim": None,
                "visual_sim": round(clamp01(score), 6),
                "exact": None,
            }
            items.append(item)
        return items

    def _search_in_connection(
        self,
        conn: sqlite3.Connection,
        image: Image.Image,
        filters: Mapping[str, Any],
    ) -> dict[str, Any]:
        args = filter_args(filters)
        if filters["media_type"] == "audio":
            return self._empty(filters, [], "audio")
        encoder = self.provider.image_encoder()
        if encoder is None:
            return self._empty(filters, ["visual: unavailable"], "unavailable")
        allowed, excluded = self._candidate_scope(conn, args)
        if allowed is not None and not allowed:
            return self._empty(filters, [], "no_candidates")
        try:
            query_vector = _encode_query_vector(encoder, image)
        except Exception:
            return self._empty(filters, ["visual: unavailable"], "encode_failed")
        loaded = self.cache.load(conn, "image", encoder.model_name)
        if len(loaded) == 0:
            return self._empty(filters, [], "no_vectors")
        ranked = loaded.top_k(query_vector, allowed, len(loaded), excluded=excluded)
        mode = str(filters.get("match_mode", "similar_scene"))
        floor = (
            image_scene_relevance_floor(encoder.model_name)
            if mode == "similar_scene"
            else image_query_relevance_floor(encoder.model_name)
        )
        matched = [(asset_id, score) for asset_id, score in ranked if score >= floor]
        if not matched:
            return self._empty(filters, [], "no_match")
        offset, limit = int(filters["offset"]), int(filters["limit"])
        page_scores = matched[offset : offset + limit]
        return {
            "items": self._page_items(conn, page_scores),
            "total": len(matched),
            "limit": limit,
            "offset": offset,
            "notes": [],
            "zero_hit": False,
            "hint": "",
            "weak_items": [],
        }

    def _run(self, principal: Principal, data: bytes, mime: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        if "query" in payload:
            raise_invalid(
                [field_error("query", "unknown_key", "传图搜图不支持 query 参数", "直接上传图片或传入 image_key")],
                guide="search",
            )
        if payload.get("sort") not in (None, "relevance"):
            raise_invalid(
                [field_error("sort", "enum", "传图搜图固定按画面相似度排序", "移除 sort 参数或使用 relevance")],
                guide="search",
            )
        match_mode = validate_image_match_params(payload)
        filters = normalize_filters({k: v for k, v in payload.items() if k != "match_mode"})
        filters["match_mode"] = match_mode
        image = decode_query_image(data, mime)
        with self._connection() as conn:
            result = self._search_in_connection(conn, image, filters)
            self._record(conn, principal, result)
        return result

    def search_by_image_bytes(
        self, principal: Principal, data: bytes, mime: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        """REST 入口：请求体直接是图片字节，mime 为其 Content-Type。"""
        return self._run(principal, data, mime, payload)

    def search_by_image_key(self, principal: Principal, image_key: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """MCP 入口：image_key 必须是通过 get_upload_url(purpose=preview) 上传的查询图片对象。"""
        key = validate_preview_key(image_key)
        mime = mime_for_object_key(key)
        if mime not in IMAGE_QUERY_MIMES:
            raise _unsupported("查询图片仅支持 JPEG/PNG/WebP", "使用 previews/ 下的图片对象 key")
        size_bytes = self.objects.size_bytes(key)
        if size_bytes > IMAGE_QUERY_MAX_BYTES:
            raise CubbyError(
                "PAYLOAD_TOO_LARGE",
                "查询图片超过大小上限",
                hint="压缩或缩小查询图片后重新上传（最大 10 MB）",
                details={"max_bytes": IMAGE_QUERY_MAX_BYTES, "size_bytes": size_bytes},
            )
        data = self.objects.read_bytes(key)
        return self._run(principal, data, mime, payload)
