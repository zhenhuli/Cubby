"""构建真实库 B0 检索基线包（仓库外输出，只读来源库，D-097）。

产物全部写入 --out-dir（拒绝写入仓库目录）：
- filters.jsonl：动态硬过滤期望（confirmed，SQL 实时计数）；
- filename_queries.jsonl：文件名盲测集（无争议 confirmed 金标）；
- literal_slices.jsonl：标题字面包含单字证据切片（confirmed）；
- usage_intent_pool.jsonl：去输入法拼音碎片的真实意图查询池（含疑似纯拼音参考标记）；
- pooled_review_template.jsonl：真实意图查询 Top-20 候选待人工标注模板（draft，填完确认后再转 confirmed）；
- queries.jsonl（可选，仅当传 --queries 时原样迁移，不篡改原金标与 review_status）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cubby_library import runtime  # noqa: E402
from cubby_library.auth.principal import host_principal  # noqa: E402
from cubby_library.errors import CubbyError  # noqa: E402
from cubby_library.interfaces.context import build_context  # noqa: E402
from scripts.build_eval_set import build_filter_cases, ensure_outside_repo, export_usage_queries  # noqa: E402
from scripts.eval_kit.b0 import (  # noqa: E402
    build_filename_cases,
    build_literal_cases,
    build_pooled_template,
    is_ime_fragment,
    looks_like_pure_pinyin,
)
from scripts.eval_kit.dataset import (  # noqa: E402
    DatasetError,
    FilterCase,
    load_filter_cases,
    read_jsonl,
    write_json,
    write_jsonl,
)
from scripts.eval_kit.library_ops import (  # noqa: E402
    backup_sqlite_snapshot,
    ensure_selected_vectors_ready,
    library_signature,
    prepare_home_config,
    read_library_metadata,
)


def _migrate_filter_case(case: FilterCase) -> dict[str, Any]:
    expect = {key: value for key, value in case.expect.items() if key != "expected_total"}
    if not case.query:
        expect["expected_total_from_filter"] = True
    return {
        "case_id": case.case_id,
        "query": case.query,
        "filters": case.filters,
        "expect": expect,
        "review_status": "confirmed",
        "source": case.source,
    }


def _default_models_from() -> Path | None:
    configured = os.environ.get("CUBBY_EVAL_MODELS_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    try:
        return runtime.resolve_home() / "models"
    except CubbyError:
        return None


def _select_pooled_queries(usage_items: list[dict[str, Any]], covered_queries: set[str], pool_size: int) -> list[str]:
    candidates = [
        str(item["query"])
        for item in usage_items
        if not looks_like_pure_pinyin(str(item["query"])) and str(item["query"]).strip()
    ]
    unseen = [q for q in candidates if q not in covered_queries]
    chosen = unseen[:pool_size]
    if len(chosen) < pool_size:
        for q in candidates:
            if q not in chosen:
                chosen.append(q)
            if len(chosen) >= pool_size:
                break
    return chosen


def _collect_pooled_results(
    library_home: Path,
    models_from: Path,
    queries: list[str],
    *,
    top_k: int = 20,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """在来源库的临时一致性副本上同步补齐向量后检索 Top-K，仅用于生成人工标注候选池。"""
    with tempfile.TemporaryDirectory(prefix="cubby-b0-pool-") as temp_dir:
        home = Path(temp_dir) / "home"
        backup_sqlite_snapshot(library_home / "data" / "library.db", home / "data" / "library.db")
        source_vocab = library_home / "config" / "vocabulary.json"
        if source_vocab.is_file():
            (home / "config").mkdir(parents=True, exist_ok=True)
            (home / "config" / "vocabulary.json").write_bytes(source_vocab.read_bytes())
        prepare_home_config(home, models_from)
        ctx = build_context(home, start_worker=False, start_maintenance=False)
        try:
            readiness = ensure_selected_vectors_ready(ctx, source_objects_root=library_home / "data" / "objects")
            principal = host_principal()
            items: list[dict[str, Any]] = []
            for query in queries:
                response = ctx.services.search.search(principal, {"query": query, "limit": top_k})
                items.append({"query": query, "results": list(response.get("items") or [])})
            return items, readiness
        finally:
            ctx.close()


def _read_existing_query_rows(raw_path: str | None) -> tuple[list[dict[str, Any]], set[str]]:
    if not raw_path:
        return [], set()
    path = Path(raw_path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"已有查询金标文件不存在：{path}")
    rows = read_jsonl(path)
    covered = {str(row.get("query") or "").strip() for row in rows if row.get("query")}
    return rows, covered


def build_b0_package(
    library_home: Path,
    out_dir: Path,
    *,
    models_from: Path | None = None,
    queries_path: Path | None = None,
    filters_path: Path | None = None,
    usage_limit: int = 500,
    pool_size: int = 120,
    skip_pooled_search: bool = False,
) -> dict[str, Any]:
    resolved_out = ensure_outside_repo(out_dir)
    resolved_home = library_home.expanduser().resolve()
    db_path = resolved_home / "data" / "library.db"
    if not db_path.is_file():
        raise FileNotFoundError(f"未找到素材库数据库：{db_path}")
    metadata = read_library_metadata(db_path)
    lib_sig = library_signature(metadata)
    active = [meta for meta in metadata.values() if meta.get("status") == "active"]

    raw_usage = export_usage_queries(db_path, usage_limit, exclude_ime=False)
    clean_usage = [item for item in raw_usage if not is_ime_fragment(str(item["query"]))]
    ime_filtered = len(raw_usage) - len(clean_usage)
    intent_pool_rows = [
        {**item, "suspected_pure_pinyin": looks_like_pure_pinyin(str(item["query"]))} for item in clean_usage
    ]

    if filters_path is not None:
        filters = [_migrate_filter_case(case) for case in load_filter_cases(filters_path)]
    else:
        filters = build_filter_cases(metadata, clean_usage)
        for item in filters:
            item["review_status"] = "confirmed"

    existing_queries, covered_queries = _read_existing_query_rows(
        str(queries_path) if queries_path is not None else None
    )
    filename_cases = build_filename_cases(metadata)
    literal_cases = build_literal_cases(metadata)

    resolved_out.mkdir(parents=True, exist_ok=True)
    write_jsonl(resolved_out / "filters.jsonl", filters)
    write_jsonl(resolved_out / "filename_queries.jsonl", filename_cases)
    write_jsonl(resolved_out / "literal_slices.jsonl", literal_cases)
    write_jsonl(resolved_out / "usage_intent_pool.jsonl", intent_pool_rows)
    files = [
        "filters.jsonl",
        "filename_queries.jsonl",
        "literal_slices.jsonl",
        "usage_intent_pool.jsonl",
    ]
    if queries_path is not None:
        write_jsonl(resolved_out / "queries.jsonl", existing_queries)
        files.append("queries.jsonl")

    pooled_count = 0
    readiness: dict[str, Any] | None = None
    if not skip_pooled_search and models_from is not None:
        selected = _select_pooled_queries(clean_usage, covered_queries, pool_size)
        if selected:
            pooled_items, readiness = _collect_pooled_results(resolved_home, models_from, selected, top_k=20)
            template = build_pooled_template(pooled_items, lib_sig)
            write_jsonl(resolved_out / "pooled_review_template.jsonl", template)
            files.append("pooled_review_template.jsonl")
            pooled_count = len(template)

    summary = {
        "schema": "cubby-b0-package-1",
        "library_signature": lib_sig,
        "active_assets": len(active),
        "library_signature_short": lib_sig[:12],
        "filters": len(filters),
        "filename_queries": len(filename_cases),
        "literal_slices": len(literal_cases),
        "usage_raw_distinct": len(raw_usage),
        "usage_ime_filtered": ime_filtered,
        "usage_intent_pool": len(intent_pool_rows),
        "usage_suspected_pure_pinyin_marked": sum(1 for r in intent_pool_rows if r["suspected_pure_pinyin"]),
        "existing_queries_copied": len(existing_queries) if queries_path is not None else 0,
        "pooled_review_templates": pooled_count,
        "vector_readiness_for_pooling": readiness,
        "files": files,
        "next_steps": [
            "1. 文件名盲测与字面证据切片已是 confirmed 无争议金标，"
            "可立即用 eval_retrieval.py --mode real --slice 跑基线。",
            "2. filters.jsonl 全部客观硬过滤用例已 confirmed（期望由临时库 SQL 实时计算），可直接跑。",
            "3. pooled_review_template.jsonl 为 draft 待标注模板：核对原素材后填 expected.must_hit/should_hit"
            "（judged_pool 保留已核对候选全集），确认后把 review_status 改为 confirmed，合并为开放域 B0 金标。",
            "4. 未填 library_signature 的 zero_hit 负例始终硬卡门禁；若某负例只对当前库成立，"
            "可填当前 library_signature，以后库内容变化时它会自动转入 stale 观测区提醒复核。",
            "5. 所有金标、盲测集与报告只保存在本仓库外目录，禁止提交进 Git。",
        ],
    }
    write_json(resolved_out / "build_b0_summary.json", summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建真实库 B0 检索基线包（输出必须在仓库外）")
    parser.add_argument("--library-home", default=None, help="Cubby 数据目录（默认当前环境 home）")
    parser.add_argument("--out-dir", required=True, help="输出目录（必须在仓库外）")
    parser.add_argument(
        "--models-from", default=None, help="models 目录（用于 pooled 候选检索；--skip-pooled-search 时无需提供）"
    )
    parser.add_argument("--queries", default=None, help="可选：已有真实库 queries.jsonl，原样复制到 B0 目录统一管理")
    parser.add_argument(
        "--filters", default=None, help="可选：已有 filters.jsonl，迁移为动态硬过滤期望；缺省按当前库派生"
    )
    parser.add_argument("--usage-limit", type=int, default=500, help="usage 查询池导出上限（默认 500）")
    parser.add_argument("--pool-size", type=int, default=120, help="pooled 待标注模板查询数上限（默认 120）")
    parser.add_argument(
        "--skip-pooled-search", action="store_true", help="跳过模型检索与 pooled 模板生成（快速派生其余文件）"
    )
    args = parser.parse_args(argv)

    raw_home = args.library_home
    if raw_home is None:
        try:
            raw_home = str(runtime.resolve_home())
        except CubbyError as exc:
            print(f"错误：{exc.message}", file=sys.stderr)
            return 2
    raw_models = Path(args.models_from).expanduser() if args.models_from else _default_models_from()
    if not args.skip_pooled_search and (raw_models is None or not Path(raw_models).is_dir()):
        print(
            "错误：生成 pooled 模板需要有效的 --models-from 目录；若只需快速派生可传 --skip-pooled-search",
            file=sys.stderr,
        )
        return 2

    try:
        summary = build_b0_package(
            Path(raw_home),
            Path(args.out_dir),
            models_from=Path(raw_models) if raw_models is not None else None,
            queries_path=Path(args.queries) if args.queries else None,
            filters_path=Path(args.filters) if args.filters else None,
            usage_limit=max(1, args.usage_limit),
            pool_size=max(1, args.pool_size),
            skip_pooled_search=bool(args.skip_pooled_search),
        )
    except (DatasetError, FileNotFoundError, RuntimeError, ValueError, CubbyError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
