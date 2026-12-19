#!/usr/bin/env python3
"""Cubby 性能基准脚本（独立于 verify.py）：合成资产、核心接口延迟、混合并发与内存。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from cubby_library import runtime  # noqa: E402
from cubby_library.auth.principal import host_principal  # noqa: E402
from cubby_library.config import load_config  # noqa: E402
from cubby_library.embedding.compose import compose_text, image_source_hash, image_source_key, text_hash  # noqa: E402
from cubby_library.embedding.model_cards import missing_files, resolve_card  # noqa: E402
from cubby_library.embedding.provider import EncoderSet, missing_runtime_dependencies  # noqa: E402
from cubby_library.errors import CubbyError  # noqa: E402
from cubby_library.interfaces.context import build_context  # noqa: E402
from cubby_library.interfaces.rest.app import create_app  # noqa: E402
from cubby_library.storage.db import connect, transaction  # noqa: E402
from cubby_library.storage.objects import ObjectStore  # noqa: E402

FloatArray = np.ndarray[Any, np.dtype[np.float32]]
DIM = 512
DEFAULT_QUERIES = ["橘猫窗台", "海边日落晚霞", "舒缓背景音乐", "下雨街道", "森林阳光", "城市夜景", "红色丝绸", "机器人"]
DEFAULT_DESCRIPTION = "合成基准素材描述：包含主体、场景、光线、构图与适用段落，用于测试检索与分页性能。"
TARGETS = {
    "search_p95_ms": 800.0,
    "cold_search_ms": 3000.0,
    "list_p95_ms": 200.0,
    "create_p95_ms": 300.0,
    "media_first_byte_p95_ms": 200.0,
    "startup_ms": 5000.0,
    "mixed_search_p95_ms": 2000.0,
    "mixed_create_p95_ms": 1000.0,
    "rss_mb": 2048.0,
}
ASSET_SQL = (
    "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, category, caption, description, "
    "extra_keywords_json, attributes_json, transcript, technical_json, preview_key, proxy_key, status, "
    "revision, owner, batch_id, created_at, updated_at, archived_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
)
TAG_SQL = "INSERT INTO asset_tags(asset_id, tag, origin, created_at) VALUES(?,?,'manual',?)"
FTS_SQL = (
    "INSERT INTO assets_fts(asset_id, caption, description, tags, extra_keywords, transcript, attributes_text) "
    "VALUES(?,?,?,?,?,?,?)"
)
EMB_SQL = (
    "INSERT INTO asset_embeddings(asset_id, modality, model, dim, vec, text_hash, updated_at) VALUES(?,?,?,?,?,?,?)"
)


def _pow_vectors() -> list[bytes]:
    rng = np.random.default_rng(20261217)
    pool = rng.normal(size=(256, DIM)).astype(np.float32)
    pool /= np.linalg.norm(pool, axis=1, keepdims=True)
    return [pool[index].astype("<f4").tobytes() for index in range(256)]


VECTOR_POOL = _pow_vectors()


class BenchTextEncoder:
    model_name = "bge-small-zh-v1.5"

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        seed = int.from_bytes(hashlib.sha256((texts[0] if texts else "").encode()).digest()[:4], "big") % 256
        rng = np.random.default_rng(seed)
        vector = rng.normal(size=(1, DIM)).astype(np.float32)
        vector /= np.linalg.norm(vector)
        return vector


class BenchImageEncoder:
    model_name = "chinese-clip-vit-b16"

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        return BenchTextEncoder().encode_texts(texts)

    def encode_images(self, images: Sequence[Any]) -> FloatArray:
        return BenchTextEncoder().encode_texts([str(len(images))])


def _p95(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))
    return float(ordered[position])


def _rss_mb() -> float:
    if os.name == "nt":
        return _rss_mb_windows()
    try:
        text = Path("/proc/self/status").read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith("VmRSS:"):
                return round(float(line.split()[1]) / 1024.0, 2)
    except OSError:
        pass
    try:
        import resource

        usage = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        return round(usage / (1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0), 2)
    except Exception:
        return 0.0


def _rss_mb_windows() -> float:
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.windll.psapi  # type: ignore[attr-defined]
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    result = psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    if not result:
        return 0.0
    return round(float(counters.WorkingSetSize) / (1024.0 * 1024.0), 2)


def _make_png(index: int) -> bytes:
    color = (index & 255, (index >> 8) & 255, (index >> 16) & 255)
    buffer = BytesIO()
    Image.new("RGB", (16, 16), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _default_models_from() -> Path | None:
    configured = os.environ.get("CUBBY_EVAL_MODELS_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    try:
        return runtime.resolve_home() / "models"
    except CubbyError:
        return None


def _prepare_home(temp_root: Path, mode: str, models_from: Path | None) -> Path:
    home = temp_root / "home"
    (home / "config").mkdir(parents=True, exist_ok=True)
    (home / "config" / "cubby.json").write_text(
        json.dumps({"server": {"open_browser": False}, "vector": {"mode": "on"}}, ensure_ascii=False),
        encoding="utf-8",
    )
    if mode == "real":
        if models_from is None:
            raise FileNotFoundError(
                "未解析到模型目录：请设置 CUBBY_EVAL_MODELS_DIR、先执行 cubby home set <目录>，或显式传入 --models-from"
            )
        config = load_config(home, env={})
        missing_deps = missing_runtime_dependencies()
        if missing_deps:
            raise RuntimeError(f"缺少向量运行时依赖：{', '.join(missing_deps)}")
        for kind, name in (("text", config.vector.text_model), ("image", config.vector.image_model)):
            source = models_from / name
            card = resolve_card(name, source)
            if card.modality != kind:
                raise FileNotFoundError(f"模型卡声明的模态（{card.modality}）与当前配置（{kind}）不一致：{source}")
            missing = missing_files(card, source)
            if missing:
                raise FileNotFoundError(f"模型目录不可用：{source}（缺失 {', '.join(missing)}）")
            destination = home / "models" / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.symlink(source, destination, target_is_directory=True)
            except OSError:
                shutil.copytree(source, destination)
    return home


@dataclass
class SeedContext:
    text_model: str
    image_model: str
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    tag_rows: list[tuple[Any, ...]] = field(default_factory=list)
    fts_rows: list[tuple[Any, ...]] = field(default_factory=list)
    emb_rows: list[tuple[Any, ...]] = field(default_factory=list)


def _seed_asset(index: int, seed: SeedContext, now: str) -> dict[str, Any]:
    bucket = index % 10
    media_type = "image" if bucket < 4 else ("video" if bucket < 8 else "audio")
    prefix = {"image": "images", "video": "videos", "audio": "audios"}[media_type]
    category = (
        ""
        if media_type == "image"
        else ("clip" if media_type == "video" and index % 2 == 0 else ("raw" if media_type == "video" else "bgm"))
    )
    asset_id = "as_" + hashlib.sha256(f"bench-asset-{index}".encode()).hexdigest()[:12]
    asset_key = (
        f"{prefix}/2026/12/{index + 1:012x}.png" if media_type == "image" else f"{prefix}/2026/12/{index + 1:012x}.mp4"
    )
    if media_type == "audio":
        asset_key = f"audios/2026/12/{index + 1:012x}.mp3"
    preview_key = None if media_type == "image" else f"previews/2026/12/{index + 1:012x}.jpg"
    theme = DEFAULT_QUERIES[index % len(DEFAULT_QUERIES)]
    caption = f"合成素材 {index} {theme}"
    description = f"{caption}。{DEFAULT_DESCRIPTION}"
    tags = [theme, "素材" if index % 3 else "空镜"]
    extra_keywords = [f"关键词{index % 50}", theme]
    attributes = {"主题": theme, "序号": index % 100}
    transcript = "这是一段语音合成逐字稿内容用于测试全文检索。" if category == "voice" else ""
    technical = {"mime": "image/png", "size_bytes": 100, "source_filename": f"s{index}.png", "width": 16, "height": 16}
    if media_type == "video":
        technical = {
            "mime": "video/mp4",
            "size_bytes": 100,
            "source_filename": f"s{index}.mp4",
            "duration": 8.5,
            "width": 1280,
            "height": 720,
        }
    if media_type == "audio":
        technical = {"mime": "audio/mpeg", "size_bytes": 100, "source_filename": f"s{index}.mp3", "duration": 12.5}
    values = {
        "media_type": media_type,
        "category": category,
        "caption": caption,
        "description": description,
        "extra_keywords": extra_keywords,
        "attributes": attributes,
        "transcript": transcript,
    }
    composed = compose_text(values, tags)
    query_text_hash = text_hash(seed.text_model, composed)
    vector = VECTOR_POOL[index % len(VECTOR_POOL)]
    seed.rows.append(
        (
            asset_id,
            asset_key,
            hashlib.sha256(f"bench-file-{index}".encode()).hexdigest(),
            media_type,
            category,
            caption,
            description,
            json.dumps(extra_keywords, ensure_ascii=False),
            json.dumps(attributes, ensure_ascii=False),
            transcript,
            json.dumps(technical, ensure_ascii=False),
            preview_key,
            None,
            "active",
            1,
            "本机",
            f"batch-{index % 100}",
            now,
            now,
            None,
        )
    )
    seed.tag_rows.extend((asset_id, tag, now) for tag in tags)
    attr_text = " ".join(str(value) for value in attributes.values())
    seed.fts_rows.append(
        (
            asset_id,
            caption,
            description,
            " ".join(tags + extra_keywords),
            " ".join(extra_keywords),
            transcript,
            attr_text,
        )
    )
    seed.emb_rows.append((asset_id, "text", seed.text_model, DIM, vector, query_text_hash, now))
    source_key = image_source_key(media_type, asset_key, preview_key)
    if source_key is not None:
        image_digest = image_source_hash(seed.image_model, source_key)
        seed.emb_rows.append((asset_id, "image", seed.image_model, DIM, vector, image_digest, now))
    return {"asset_id": asset_id, "asset_key": asset_key, "caption": caption, "description": description, "tags": tags}


def _seed_index(ctx: Any, total_assets: int) -> tuple[str, dict[str, Any]]:
    seed = SeedContext(text_model=ctx.config.vector.text_model, image_model=ctx.config.vector.image_model)
    now = "2026-12-17T00:00:00Z"
    first_info: dict[str, Any] = {}
    connection = connect(ctx.db_path)
    try:
        with transaction(connection):
            for index in range(total_assets):
                info = _seed_asset(index, seed, now)
                if index == 0:
                    first_info = info
                if len(seed.rows) >= 1000:
                    _flush_seed(connection, seed)
        _flush_seed(connection, seed)
    finally:
        connection.close()
    if first_info:
        ObjectStore(ctx.objects_root).write_bytes(first_info["asset_key"], _make_png(0))
    return str(first_info.get("asset_id", "")), first_info


def _flush_seed(connection: Any, seed: SeedContext) -> None:
    if seed.rows:
        connection.executemany(ASSET_SQL, seed.rows)
        connection.executemany(TAG_SQL, seed.tag_rows)
        connection.executemany(FTS_SQL, seed.fts_rows)
        connection.executemany(EMB_SQL, seed.emb_rows)
    seed.rows.clear()
    seed.tag_rows.clear()
    seed.fts_rows.clear()
    seed.emb_rows.clear()


def _encoders(mode: str) -> EncoderSet | None:
    if mode == "fake":
        return EncoderSet(BenchTextEncoder(), BenchImageEncoder())
    return None


@dataclass
class MixedResult:
    searches: list[float] = field(default_factory=list)
    creates: list[float] = field(default_factory=list)
    errors: int = 0
    error_samples: list[str] = field(default_factory=list)


def _new_create_payload(objects: ObjectStore, index: int) -> dict[str, Any]:
    data = _make_png(index)
    object_key = f"images/2026/12/{index:012x}.png"
    objects.write_bytes(object_key, data)
    caption = f"基准入库素材 {index}"
    return {
        "asset_key": object_key,
        "media_type": "image",
        "category": "",
        "caption": caption,
        "description": f"{caption}。{DEFAULT_DESCRIPTION}",
        "tags": ["基准", "入库"],
        "extra_keywords": ["性能"],
        "attributes": {"序号": index},
        "transcript": "",
        "file_hash": hashlib.sha256(data).hexdigest(),
    }


def mixed_run(ctx: Any, duration: float, clients: int, start_index: int) -> MixedResult:
    objects = ObjectStore(ctx.objects_root)
    principal = host_principal()
    deadline = time.monotonic() + duration
    counter_lock = threading.Lock()
    counter = [start_index]
    results = [MixedResult() for _ in range(clients)]

    def worker(worker_id: int) -> None:
        result = results[worker_id]
        rng = random.Random(worker_id)
        while time.monotonic() < deadline:
            try:
                if rng.random() < 0.1:
                    with counter_lock:
                        counter[0] += 1
                        index = counter[0]
                    payload = _new_create_payload(objects, index)
                    started = time.perf_counter()
                    ctx.services.assets.create_asset(principal, payload)
                    result.creates.append((time.perf_counter() - started) * 1000.0)
                else:
                    query = DEFAULT_QUERIES[rng.randrange(len(DEFAULT_QUERIES))]
                    started = time.perf_counter()
                    ctx.services.search.search(principal, {"query": query, "limit": 20})
                    result.searches.append((time.perf_counter() - started) * 1000.0)
            except Exception as exc:
                result.errors += 1
                if len(result.error_samples) < 3:
                    result.error_samples.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=worker, args=(item,), daemon=True) for item in range(clients)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    merged = MixedResult()
    for item in results:
        merged.searches.extend(item.searches)
        merged.creates.extend(item.creates)
        merged.errors += item.errors
        merged.error_samples.extend(item.error_samples[:3])
    return merged


def _measure_http(app: Any, first_asset_id: str, samples: int, headers: dict[str, str]) -> tuple[float, float]:
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000), headers=headers)
    list_latencies: list[float] = []
    media_latencies: list[float] = []
    try:
        for index in range(samples):
            started = time.perf_counter()
            response = client.get("/api/assets", params={"limit": 20, "offset": (index * 13) % 1000})
            list_latencies.append((time.perf_counter() - started) * 1000.0)
            if response.status_code != 200:
                raise RuntimeError(f"列表接口返回 {response.status_code}")
            started = time.perf_counter()
            media = client.get(f"/api/assets/{first_asset_id}/media", headers={"Range": "bytes=0-0"})
            media_latencies.append((time.perf_counter() - started) * 1000.0)
            if media.status_code != 206:
                raise RuntimeError(f"媒体接口返回 {media.status_code}")
    finally:
        client.close()
    return _p95(list_latencies), _p95(media_latencies)


def _measure_creates(ctx: Any, samples: int, start_index: int) -> tuple[float, int]:
    objects = ObjectStore(ctx.objects_root)
    principal = host_principal()
    prepared = []
    for offset in range(samples):
        index = start_index + offset
        data = _make_png(index)
        object_key = f"images/2026/12/{index:012x}.png"
        objects.write_bytes(object_key, data)
        prepared.append((object_key, data, index))
    latencies: list[float] = []
    created = 0
    for object_key, data, index in prepared:
        caption = f"基准创建素材 {index}"
        payload = {
            "asset_key": object_key,
            "media_type": "image",
            "category": "",
            "caption": caption,
            "description": f"{caption}。{DEFAULT_DESCRIPTION}",
            "tags": ["基准", "创建"],
            "extra_keywords": ["性能"],
            "attributes": {"序号": index},
            "transcript": "",
            "file_hash": hashlib.sha256(data).hexdigest(),
        }
        started = time.perf_counter()
        ctx.services.assets.create_asset(principal, payload)
        latencies.append((time.perf_counter() - started) * 1000.0)
        created += 1
    return _p95(latencies), created


def _target_row(metrics: dict[str, Any], name: str) -> dict[str, Any]:
    value = float(metrics.get(name, 0.0))
    target = float(TARGETS[name])
    return {"metric": name, "value": round(value, 2), "target": target, "pass": value <= target}


def run_bench(args: argparse.Namespace) -> dict[str, Any]:
    raw_models = getattr(args, "models_from", None)
    models_from = Path(raw_models) if raw_models else None
    if args.mode == "real" and models_from is None:
        models_from = _default_models_from()
    with tempfile.TemporaryDirectory(prefix="cubby-bench-") as directory:
        started = time.perf_counter()
        home = _prepare_home(Path(directory), args.mode, models_from)
        context_started = time.perf_counter()
        ctx = build_context(home, encoders=_encoders(args.mode), start_worker=False)
        app = create_app(context=ctx)
        startup_ms = (time.perf_counter() - context_started) * 1000.0
        try:
            principal = host_principal()
            seed_started = time.perf_counter()
            first_id, _info = _seed_index(ctx, args.assets)
            seed_seconds = time.perf_counter() - seed_started
            cold_started = time.perf_counter()
            ctx.services.search.search(principal, {"query": DEFAULT_QUERIES[0], "limit": 20})
            cold_search_ms = (time.perf_counter() - cold_started) * 1000.0
            search_latencies: list[float] = []
            for index in range(args.search_samples):
                query = DEFAULT_QUERIES[index % len(DEFAULT_QUERIES)]
                query_started = time.perf_counter()
                ctx.services.search.search(principal, {"query": query, "limit": 20})
                search_latencies.append((time.perf_counter() - query_started) * 1000.0)
            host_headers = {"Authorization": f"Bearer {ctx.token_service.ensure_host_token().secret}"}
            list_p95, media_p95 = _measure_http(app, first_id, args.list_samples, host_headers)
            create_p95, created_count = _measure_creates(ctx, args.create_samples, args.assets + 1000)
            mixed = MixedResult()
            if args.concurrency_seconds > 0:
                mixed = mixed_run(ctx, args.concurrency_seconds, args.mixed_clients, args.assets + 50000)
            mixed_requests = len(mixed.searches) + len(mixed.creates)
            metrics: dict[str, Any] = {
                "mode": args.mode,
                "assets": args.assets,
                "seed_seconds": round(seed_seconds, 2),
                "startup_ms": round(startup_ms, 2),
                "cold_search_ms": round(cold_search_ms, 2),
                "search_p95_ms": round(_p95(search_latencies), 2),
                "list_p95_ms": round(list_p95, 2),
                "create_p95_ms": round(create_p95, 2),
                "media_first_byte_p95_ms": round(media_p95, 2),
                "search_samples": len(search_latencies),
                "create_samples": created_count,
                "mixed_seconds": args.concurrency_seconds,
                "mixed_clients": args.mixed_clients,
                "mixed_requests": mixed_requests,
                "mixed_search_p95_ms": round(_p95(mixed.searches), 2),
                "mixed_create_p95_ms": round(_p95(mixed.creates), 2),
                "mixed_errors": mixed.errors,
                "mixed_error_samples": mixed.error_samples[:3],
                "mixed_error_rate": round(mixed.errors / mixed_requests, 6) if mixed_requests else 0.0,
                "rss_mb": _rss_mb(),
                "elapsed_seconds": round(time.perf_counter() - started, 2),
            }
            target_names = [
                "search_p95_ms",
                "cold_search_ms",
                "list_p95_ms",
                "create_p95_ms",
                "media_first_byte_p95_ms",
                "startup_ms",
                "mixed_search_p95_ms",
                "mixed_create_p95_ms",
                "rss_mb",
            ]
            metrics["targets"] = [_target_row(metrics, name) for name in target_names]
            return metrics
        finally:
            ctx.close()


def _print_report(report: dict[str, Any]) -> None:
    print(
        f"模式：{report['mode']}；资产：{report['assets']}；建库耗时：{report['seed_seconds']} 秒；"
        f"总耗时：{report['elapsed_seconds']} 秒"
    )
    print(
        f"冷查询：{report['cold_search_ms']} ms；搜索 p95：{report['search_p95_ms']} ms；"
        f"列表 p95：{report['list_p95_ms']} ms；创建 p95：{report['create_p95_ms']} ms；"
        f"媒体首字节 p95：{report['media_first_byte_p95_ms']} ms；启动：{report['startup_ms']} ms"
    )
    print(
        f"混合并发（{report['mixed_clients']} 客户端 / {report['mixed_seconds']} 秒）："
        f"请求 {report['mixed_requests']}，"
        f"搜索 p95 {report['mixed_search_p95_ms']} ms，创建 p95 {report['mixed_create_p95_ms']} ms，"
        f"错误 {report['mixed_errors']}（{report['mixed_error_rate']:.4%}）"
    )
    print(f"进程常驻内存：{report['rss_mb']} MB")
    print("目标核对：")
    for row in report["targets"]:
        mark = "达标" if row["pass"] else "未达标"
        print(f"  {row['metric']} = {row['value']}（目标 ≤ {row['target']}）→ {mark}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cubby 性能基准（50,000 合成资产 / 混合并发 60 秒）")
    parser.add_argument(
        "--mode", choices=["fake", "real"], default="fake", help="fake=假编码器测服务开销；real=真实模型查询端到端"
    )
    parser.add_argument("--assets", type=int, default=50000, help="合成资产数量（默认 50000）")
    parser.add_argument(
        "--models-from",
        default=None,
        help="包含文本/图像模型子目录的 models 目录（默认 CUBBY_EVAL_MODELS_DIR，其次当前环境数据目录下 models）",
    )
    parser.add_argument("--concurrency-seconds", type=float, default=60.0, help="混合并发持续秒数（默认 60）")
    parser.add_argument("--mixed-clients", type=int, default=20, help="混合并发客户端数（默认 20）")
    parser.add_argument("--search-samples", type=int, default=50)
    parser.add_argument("--list-samples", type=int, default=30)
    parser.add_argument("--create-samples", type=int, default=10)
    parser.add_argument("--json-out", help="把完整指标写入 JSON 文件")
    args = parser.parse_args(argv)
    if args.assets < 10 or args.list_samples < 1 or args.search_samples < 1:
        print("错误：--assets 至少为 10，采样数必须为正整数", file=sys.stderr)
        return 2
    try:
        report = run_bench(args)
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"基准失败：{exc}", file=sys.stderr)
        return 2
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
