"""后台单线程向量 worker：异步编码文本/图像向量、记录失败并维护缓存（docs/05 §4）。"""

from __future__ import annotations

import logging
import queue
import sqlite3
import threading
import time
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image

from cubby_library.config import Config
from cubby_library.embedding.cache import VectorCache
from cubby_library.embedding.compose import image_source_hash, image_source_key
from cubby_library.embedding.encoders import ImageEncoder, TextEncoder, encoder_hash_key
from cubby_library.embedding.provider import EncoderProvider
from cubby_library.embedding.views import expected_text_views
from cubby_library.storage.assets import AssetRow, get_asset_row, get_asset_tags, list_asset_ids
from cubby_library.storage.db import connect, transaction, utc_now_iso
from cubby_library.storage.embeddings import (
    clear_failure,
    get_embedding_meta,
    has_other_model_embeddings,
    load_embedding_hashes,
    prune_embeddings,
    record_failure,
    upsert_embedding,
)
from cubby_library.storage.objects import ObjectStore

_LOG = logging.getLogger(__name__)
_QUEUE_TIMEOUT = 0.2


def _validated_vector(matrix: np.ndarray, *, expect_rows: int) -> list[float]:
    rows = _validated_rows(matrix, expect_rows=expect_rows)
    return rows[0]


def _validated_rows(matrix: np.ndarray, *, expect_rows: int) -> list[list[float]]:
    array = np.asarray(matrix, dtype=np.float32)
    if array.ndim != 2 or array.shape[0] != expect_rows or array.shape[1] == 0:
        raise ValueError("编码器输出形状非法")
    out: list[list[float]] = []
    for index in range(expect_rows):
        vector = array[index].astype(np.float64)
        if not bool(np.all(np.isfinite(vector))):
            raise ValueError("编码器输出包含非有限数值")
        norm = float(np.linalg.norm(vector))
        if norm <= 1e-12:
            raise ValueError("编码器输出零向量")
        out.append([float(item) for item in (vector / norm)])
    return out


def _hash_entry_fresh(entry: tuple[int, int, str] | None, digest: str) -> bool:
    if entry is None:
        return False
    dim, blob_len, text_hash = entry
    return dim > 0 and blob_len == dim * 4 and text_hash == digest


def _compose_values(row: AssetRow) -> dict[str, object]:
    return {
        "media_type": row.media_type,
        "category": row.category,
        "caption": row.caption,
        "description": row.description,
        "extra_keywords": row.extra_keywords,
        "attributes": row.attributes,
        "transcript": row.transcript,
    }


class VectorWorker:
    """单后台线程消费资产任务；失败只记录 vector_failures，不阻塞入库。"""

    def __init__(
        self,
        *,
        home: Path,
        config: Config,
        db_path: Path,
        objects_root: Path,
        provider: EncoderProvider,
        cache: VectorCache,
    ) -> None:
        self.home = home
        self.config = config
        self.db_path = db_path
        self.objects = ObjectStore(objects_root)
        self.provider = provider
        self.cache = cache
        self._queue: queue.Queue[tuple[str, str | None]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stopped = threading.Event()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopped.clear()
        self._thread = threading.Thread(target=self._loop, name="cubby-vector-worker", daemon=True)
        self._thread.start()
        self._queue.put(("scan", None))

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            return
        self._stopped.set()
        thread.join(timeout=5.0)
        # 超时未退出时保留 _thread 引用，避免紧接 start() 在旧线程尚未收尾时再起一个重复 worker。
        if not thread.is_alive():
            self._thread = None

    def enqueue_asset(self, asset_id: str) -> None:
        self._queue.put(("asset", asset_id))

    def enqueue_all(self) -> None:
        self._queue.put(("scan", None))

    def wait_idle(self, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._queue.unfinished_tasks == 0:
                return True
            time.sleep(0.01)
        return self._queue.unfinished_tasks == 0

    def _dispatch(self, kind: str, payload: str | None) -> None:
        if self._stopped.is_set():
            return
        if kind == "scan":
            self._scan_pending()
        elif payload is not None:
            self._process_asset_task(payload)

    def _loop(self) -> None:
        while not self._stopped.is_set():
            try:
                item = self._queue.get(timeout=_QUEUE_TIMEOUT)
            except queue.Empty:
                continue
            try:
                self._dispatch(*item)
            except Exception:
                _LOG.debug("向量 worker 任务异常", exc_info=True)
            finally:
                self._queue.task_done()

    def _connection(self) -> sqlite3.Connection:
        return connect(self.db_path)

    def _scan_pending(self) -> None:
        if not (self.provider.text_available() or self.provider.image_available()):
            return
        conn = self._connection()
        try:
            for asset_id in list_asset_ids(conn):
                if self._stopped.is_set():
                    break
                self._process_one(conn, asset_id)
        finally:
            conn.close()

    def _process_asset_task(self, asset_id: str) -> None:
        conn = self._connection()
        try:
            self._process_one(conn, asset_id)
        finally:
            conn.close()

    def _process_one(self, conn: sqlite3.Connection, asset_id: str) -> None:
        row = get_asset_row(conn, asset_id)
        if row is None:
            return
        self._process_text(conn, row)
        if self._stopped.is_set():
            return
        self._process_image(conn, row)

    def _record_error(
        self,
        conn: sqlite3.Connection,
        *,
        asset_id: str,
        modality: str,
        model: str,
        digest: str,
        exc: Exception,
        context: str = "",
    ) -> None:
        prefix = f"{context} | " if context else ""
        try:
            with transaction(conn):
                record_failure(
                    conn,
                    asset_id=asset_id,
                    modality=modality,
                    model=model,
                    text_hash=digest,
                    error=f"{prefix}{type(exc).__name__}: {exc}",
                    failed_at=utc_now_iso(),
                )
        except Exception:
            _LOG.debug("写入向量失败记录异常", exc_info=True)

    def _encode_text(self, encoder: TextEncoder, text: str) -> list[float]:
        prefix = str(getattr(encoder, "passage_prefix", ""))
        return _validated_vector(encoder.encode_texts([prefix + text]), expect_rows=1)

    def _encode_texts_batch(self, encoder: TextEncoder, texts: list[str]) -> list[list[float]]:
        prefix = str(getattr(encoder, "passage_prefix", ""))
        matrix = encoder.encode_texts([prefix + text for text in texts])
        return _validated_rows(matrix, expect_rows=len(texts))

    def _process_text(self, conn: sqlite3.Connection, row: AssetRow) -> None:
        encoder = self.provider.text_encoder()
        if encoder is None:
            return
        tags = get_asset_tags(conn, row.asset_id)
        expected = expected_text_views(_compose_values(row), tags, encoder_hash_key(encoder))
        model = encoder.model_name
        existing = load_embedding_hashes(conn, row.asset_id, "text", model)
        stale_views = [
            view for view, (_t, digest) in expected.items() if not _hash_entry_fresh(existing.get(view), digest)
        ]
        extra_views = set(existing) - set(expected)
        other_models = has_other_model_embeddings(conn, row.asset_id, "text", model)
        if not stale_views:
            if extra_views or other_models:
                with transaction(conn):
                    prune_embeddings(conn, row.asset_id, "text", model, tuple(expected))
                self.cache.invalidate("text")
            return
        digest = expected[stale_views[0]][1]
        try:
            vectors = self._encode_texts_batch(encoder, [expected[view][0] for view in stale_views])
            with transaction(conn):
                stamp = utc_now_iso()
                for view, vector in zip(stale_views, vectors, strict=True):
                    upsert_embedding(
                        conn,
                        asset_id=row.asset_id,
                        modality="text",
                        model=model,
                        vector=vector,
                        text_hash=expected[view][1],
                        updated_at=stamp,
                        view=view,
                    )
                prune_embeddings(conn, row.asset_id, "text", model, tuple(expected))
                clear_failure(conn, row.asset_id, "text")
            self.cache.invalidate("text")
        except Exception as exc:
            self._record_error(
                conn,
                asset_id=row.asset_id,
                modality="text",
                model=model,
                digest=digest,
                exc=exc,
                context=f"views={','.join(stale_views)}",
            )

    def _load_rgb(self, source_key: str) -> Image.Image:
        data = self.objects.read_bytes(source_key)
        with Image.open(BytesIO(data)) as image:
            image.load()
            return image.convert("RGB")

    def _process_image(self, conn: sqlite3.Connection, row: AssetRow) -> None:
        encoder: ImageEncoder | None = self.provider.image_encoder()
        if encoder is None or row.media_type == "audio":
            return
        source_key = image_source_key(row.media_type, row.asset_key, row.preview_key)
        if source_key is None:
            return
        digest = image_source_hash(encoder_hash_key(encoder), source_key)
        meta = get_embedding_meta(conn, row.asset_id, "image", model=encoder.model_name, view="full")
        other_models = has_other_model_embeddings(conn, row.asset_id, "image", encoder.model_name)
        if (
            meta is not None
            and meta[0] == encoder.model_name
            and meta[2] == digest
            and meta[1] > 0
            and meta[3] == meta[1] * 4
        ):
            if other_models:
                with transaction(conn):
                    prune_embeddings(conn, row.asset_id, "image", encoder.model_name, ("full",))
            return
        try:
            image = self._load_rgb(source_key)
            try:
                vector = _validated_vector(encoder.encode_images([image]), expect_rows=1)
            finally:
                image.close()
            with transaction(conn):
                upsert_embedding(
                    conn,
                    asset_id=row.asset_id,
                    modality="image",
                    model=encoder.model_name,
                    vector=vector,
                    text_hash=digest,
                    updated_at=utc_now_iso(),
                    view="full",
                )
                prune_embeddings(conn, row.asset_id, "image", encoder.model_name, ("full",))
                clear_failure(conn, row.asset_id, "image")
            self.cache.invalidate("image")
        except Exception as exc:
            self._record_error(
                conn,
                asset_id=row.asset_id,
                modality="image",
                model=encoder.model_name,
                digest=digest,
                exc=exc,
            )


class VectorRuntime:
    """服务层共享的向量依赖集合与生命周期管理。"""

    def __init__(
        self,
        *,
        home: Path,
        config: Config,
        db_path: Path,
        objects_root: Path,
        provider: EncoderProvider,
        cache: VectorCache,
        worker: VectorWorker,
    ) -> None:
        self.home = home
        self.config = config
        self.provider = provider
        self.cache = cache
        self.worker = worker

    def enqueue(self, asset_id: str) -> None:
        self.worker.enqueue_asset(asset_id)

    def enqueue_all(self) -> None:
        self.worker.enqueue_all()

    def wait_idle(self, timeout: float = 10.0) -> bool:
        return self.worker.wait_idle(timeout)

    def invalidate(self, modality: str | None = None) -> None:
        self.cache.invalidate(modality)

    def close(self) -> None:
        self.worker.stop()
