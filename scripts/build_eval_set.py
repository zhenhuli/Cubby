"""从真实素材库只读派生评测素材：过滤集、打标草稿金标与 usage 查询池。

真实库内容严禁进入仓库：本脚本拒绝把输出写到仓库目录内。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cubby_library import runtime  # noqa: E402
from cubby_library.errors import CubbyError  # noqa: E402
from scripts.eval_kit.b0 import build_filename_cases, is_ime_fragment, looks_like_pure_pinyin  # noqa: E402
from scripts.eval_kit.dataset import DatasetError, write_jsonl  # noqa: E402
from scripts.eval_kit.library_ops import read_library_metadata  # noqa: E402


def ensure_outside_repo(out_dir: Path) -> Path:
    resolved = out_dir.expanduser().resolve()
    if resolved == ROOT or resolved.is_relative_to(ROOT):
        raise DatasetError("真实评测集不得写入仓库目录，请指定仓库外的输出目录（例如 Cubby 数据目录下 eval/real）")
    return resolved


def _active_by_media(metadata: dict[str, dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for meta in metadata.values():
        if meta.get("status") == "active":
            grouped.setdefault(str(meta["media_type"]), []).append(meta)
    return grouped


def _tag_counts(active: list[dict[str, Any]]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for meta in active:
        for tag in {str(tag).strip() for tag in meta.get("tags", []) if str(tag).strip()}:
            counts[tag] += 1
    return counts


def _duration(meta: dict[str, Any]) -> float | None:
    technical = meta.get("technical") if isinstance(meta.get("technical"), dict) else {}
    value = technical.get("duration")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _filter_case(case_id: str, filters: dict[str, Any], expect: dict[str, Any], query: str = "") -> dict[str, Any]:
    return {
        "case_id": case_id,
        "query": query,
        "filters": {"limit": 20, **filters},
        "expect": expect,
        "review_status": "draft",
        "source": "usage" if query else "manual",
    }


def _media_filter_cases(grouped: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for media in sorted(grouped):
        group = grouped[media]
        cases.append(
            _filter_case(
                f"f_media_{media}",
                {"media_type": media},
                {"media_type": media, "min_items": min(len(group), 20), "expected_total_from_filter": True},
            )
        )
        by_category = Counter(str(meta["category"]) for meta in group if str(meta["category"]))
        for category in sorted(by_category):
            count = by_category[category]
            cases.append(
                _filter_case(
                    f"f_{media}_{category}",
                    {"media_type": media, "category": category},
                    {"media_type": media, "min_items": min(count, 20), "expected_total_from_filter": True},
                )
            )
    return cases


def _tag_filter_cases(active: list[dict[str, Any]], start_index: int) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    ranked = sorted(_tag_counts(active).items(), key=lambda item: (-item[1], item[0]))
    for tag, count in ranked[:5]:
        cases.append(
            _filter_case(
                f"f_tag_{start_index + len(cases)}",
                {"tags": [tag]},
                {"min_items": min(count, 20), "expected_total_from_filter": True},
            )
        )
    for tag, _count in ranked[:2]:
        cases.append(
            _filter_case(
                f"f_exclude_{start_index + len(cases)}",
                {"exclude_tags": [tag]},
                {"expected_total_from_filter": True},
            )
        )
    return cases


def _extra_filter_cases(
    grouped: dict[str, list[dict[str, Any]]], usage_queries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    durations = sorted(value for meta in grouped.get("audio", []) if (value := _duration(meta)) is not None)
    if durations:
        median = durations[len(durations) // 2]
        cases.append(
            _filter_case(
                "f_audio_duration_min",
                {"media_type": "audio", "duration_min": median},
                {"media_type": "audio", "expected_total_from_filter": True},
            )
        )
    for media in sorted(grouped):
        if len(grouped[media]) >= 4:
            cases.append(
                _filter_case(
                    f"f_pagination_{media}",
                    {"media_type": media, "limit": 3, "offset": 1},
                    {"media_type": media, "min_items": 3},
                )
            )
            break
    if usage_queries:
        query = next(
            (str(row["query"]) for row in usage_queries if len(str(row["query"])) >= 6),
            str(usage_queries[0]["query"]),
        )
        for media in ("video", "audio"):
            if grouped.get(media):
                cases.append(
                    _filter_case(f"f_query_{media}", {"media_type": media}, {"media_type": media}, query=query)
                )
    return cases


def build_filter_cases(
    metadata: dict[str, dict[str, Any]], usage_queries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    active = [meta for meta in metadata.values() if meta.get("status") == "active"]
    grouped = _active_by_media(metadata)
    cases = _media_filter_cases(grouped)
    cases.extend(_tag_filter_cases(active, len(cases)))
    cases.extend(_extra_filter_cases(grouped, usage_queries))
    return cases


def build_tagging_cases(metadata: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for asset_id in sorted(metadata):
        meta = metadata[asset_id]
        if meta.get("status") != "active":
            continue
        tags = [str(tag) for tag in meta.get("tags", []) if str(tag).strip()]
        if not tags:
            continue
        cases.append(
            {
                "case_id": f"tag_{asset_id}",
                "asset_ref": asset_id,
                "media_type": meta["media_type"],
                "review_status": "draft",
                "source": "manual",
                "gold": {
                    "derived_from": "current_metadata",
                    "category": meta["category"],
                    "tags": tags,
                    "attributes_required": dict(meta.get("attributes", {})),
                    "caption_required": [],
                    "description_required": [],
                    "transcript_required": [],
                    "forbidden_terms": [],
                },
            }
        )
    return cases


def export_usage_queries(db_path: Path, limit: int, *, exclude_ime: bool = True) -> list[dict[str, Any]]:
    """导出真实搜索词频次；exclude_ime=True 时剔除输入法未上屏拼音（含 ' 或汉字紧邻拉丁字母）碎片。"""
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='usage_events'"
        ).fetchone()
        if table is None:
            return []
        rows = connection.execute(
            "SELECT query, COUNT(*) AS c, MAX(ts) AS last_ts FROM usage_events "
            "WHERE event_type='search' AND query IS NOT NULL AND TRIM(query) <> '' "
            "GROUP BY query ORDER BY c DESC, query ASC LIMIT ?",
            (max(limit, 1) * (4 if exclude_ime else 1),),
        ).fetchall()
    except sqlite3.Error as exc:
        raise DatasetError(f"读取 usage_events 失败：{exc}") from exc
    finally:
        connection.close()
    items = [{"query": str(row["query"]), "count": int(row["c"]), "last_ts": row["last_ts"]} for row in rows]
    if exclude_ime:
        items = [item for item in items if not is_ime_fragment(item["query"])]
    return items[: max(1, limit)]


def build_eval_set(library_home: Path, out_dir: Path, *, usage_limit: int = 200) -> dict[str, Any]:
    resolved_out = ensure_outside_repo(out_dir)
    db_path = library_home.expanduser() / "data" / "library.db"
    if not db_path.is_file():
        raise FileNotFoundError(f"未找到素材库数据库：{db_path}")
    metadata = read_library_metadata(db_path)
    raw_usage = export_usage_queries(db_path, usage_limit, exclude_ime=False)
    usage_queries = [item for item in raw_usage if not is_ime_fragment(item["query"])]
    filters = build_filter_cases(metadata, usage_queries)
    tagging = build_tagging_cases(metadata)
    filename_cases = build_filename_cases(metadata)
    resolved_out.mkdir(parents=True, exist_ok=True)
    write_jsonl(resolved_out / "filters.jsonl", filters)
    write_jsonl(resolved_out / "tagging_cases.jsonl", tagging)
    write_jsonl(resolved_out / "usage_queries.jsonl", usage_queries)
    write_jsonl(resolved_out / "filename_queries.jsonl", filename_cases)
    active = [meta for meta in metadata.values() if meta.get("status") == "active"]
    summary = {
        "out_dir": str(resolved_out),
        "active_assets": len(active),
        "filters": len(filters),
        "tagging_cases": len(tagging),
        "tagging_note": "tagging_cases.jsonl 为 current_metadata 快照，仅可保持 draft 供参考，禁止直接转 confirmed",
        "usage_queries": len(usage_queries),
        "usage_ime_filtered": len(raw_usage) - len(usage_queries),
        "usage_suspected_pure_pinyin": sum(1 for item in usage_queries if looks_like_pure_pinyin(item["query"])),
        "filename_queries": len(filename_cases),
        "files": [
            "filters.jsonl",
            "tagging_cases.jsonl",
            "usage_queries.jsonl",
            "filename_queries.jsonl",
        ],
    }
    (resolved_out / "build_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="从真实库只读派生评测过滤集、打标草稿金标与 usage 查询池（输出必须在仓库外）"
    )
    parser.add_argument("--library-home", default=None, help="Cubby 数据目录（默认当前环境的 home）")
    parser.add_argument("--out-dir", required=True, help="输出目录（不得位于仓库内）")
    parser.add_argument("--usage-limit", type=int, default=200, help="usage 查询池导出条数（默认 200）")
    args = parser.parse_args(argv)
    raw_home = args.library_home
    if raw_home is None:
        try:
            raw_home = str(runtime.resolve_home())
        except CubbyError as exc:
            print(f"错误：{exc.message}", file=sys.stderr)
            return 2
    try:
        summary = build_eval_set(Path(raw_home), Path(args.out_dir), usage_limit=max(1, args.usage_limit))
    except (DatasetError, FileNotFoundError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
