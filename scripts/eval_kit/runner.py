"""检索评测运行器：fixture / real 两种模式、自检、稳定性、基线、快照与退出码。"""

from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cubby_library.auth.principal import host_principal
from cubby_library.embedding.provider import missing_runtime_dependencies
from cubby_library.interfaces.context import build_context
from cubby_library.storage.db import connect
from cubby_library.storage.objects import ObjectStore
from scripts.eval_kit import failure_analysis, gates, selfcheck
from scripts.eval_kit import report as report_mod
from scripts.eval_kit.dataset import (
    DatasetError,
    FilterCase,
    QueryCase,
    file_sha256,
    load_filter_cases,
    load_query_cases,
    read_json,
    write_json,
)
from scripts.eval_kit.library_ops import (
    ensure_models_dir,
    fixture_metadata,
    fixture_signature,
    insert_fixture_assets,
    library_signature,
    prepare_home_config,
    read_library_metadata,
)
from scripts.eval_kit.metrics import case_metrics, compare_groups, filter_case_violations, group_results

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_SCHEMA = "cubby-eval-snapshot-1"
REPORT_SCHEMA = "cubby-eval-report-1"
EXIT_OK = 0
EXIT_GATE = 1
EXIT_REGRESSION = 2
EXIT_SELFCHECK = 3


@dataclass(frozen=True)
class EvalOptions:
    mode: str
    models_from: Path
    queries_path: Path
    filters_path: Path | None = None
    library_home: Path | None = None
    text_model: str | None = None
    image_model: str | None = None
    baseline_path: Path | None = None
    snapshot_path: Path | None = None
    update_snapshot: bool = False
    check_stability: bool = True
    report_dir: Path | None = None
    report_prefix: str = "eval"
    write_baseline: Path | None = None
    threshold: float = 0.05
    limit: int = 10
    verbose: bool = True


@dataclass
class _Prepared:
    meta_by_id: dict[str, dict[str, Any]]
    resolve: Any
    id_to_ref: dict[str, str]
    library_media_types: set[str]
    library_signature: str
    library_assets: int
    ready_vectors: dict[str, int]
    failed_vectors: dict[str, int]


def _git_commit() -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        output = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=flags,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return output.stdout.strip() or "unknown"


def _config_snapshot() -> dict[str, Any]:
    from cubby_library.retrieval import constants

    return {
        "route_k": constants.ROUTE_K,
        "rrf_k": constants.RRF_K,
        "route_weights": dict(constants.ROUTE_WEIGHTS),
        "rerank_weights": dict(constants.RERANK_WEIGHTS),
        "visual_semantic_gains": dict(constants.VISUAL_SEMANTIC_GAINS),
        "text_relevance_floors": dict(constants.TEXT_RELEVANCE_FLOORS),
        "audio_text_relevance_floors": dict(constants.AUDIO_TEXT_RELEVANCE_FLOORS),
        "visual_relevance_floors": dict(constants.VISUAL_RELEVANCE_FLOORS),
        "default_text_relevance_floor": constants.DEFAULT_TEXT_RELEVANCE_FLOOR,
        "default_audio_text_relevance_floor": constants.DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR,
        "default_visual_relevance_floor": constants.DEFAULT_VISUAL_RELEVANCE_FLOOR,
        "lexical_coverage_floor": constants.LEXICAL_COVERAGE_FLOOR,
        "freshness_half_life_days": constants.FRESHNESS_HALF_LIFE_DAYS,
        "tag_weight": constants.TAG_WEIGHT,
        "keyword_weight": constants.KEYWORD_WEIGHT,
    }


def _vector_counts(db_path: Path) -> tuple[dict[str, int], dict[str, int]]:
    connection = connect(db_path)
    try:
        ready_rows = connection.execute(
            "SELECT modality, COUNT(*) AS c FROM asset_embeddings GROUP BY modality"
        ).fetchall()
        failed_rows = connection.execute(
            "SELECT modality, COUNT(*) AS c FROM vector_failures GROUP BY modality"
        ).fetchall()
    finally:
        connection.close()
    return (
        {str(row["modality"]): int(row["c"]) for row in ready_rows},
        {str(row["modality"]): int(row["c"]) for row in failed_rows},
    )


def _check_models(ctx: Any) -> dict[str, Any]:
    infos = ctx.services.vectors.provider.model_infos()
    unavailable = [kind for kind, info in infos.items() if not info.available]
    if unavailable:
        reasons = "；".join(f"{kind}: {infos[kind].reason}" for kind in unavailable)
        raise RuntimeError(f"模型不可用：{reasons}")
    return {kind: info.to_dict() for kind, info in infos.items()}


def _prepare_workdir(options: EvalOptions) -> tuple[tempfile.TemporaryDirectory[str], Path]:
    temp = tempfile.TemporaryDirectory(prefix="cubby-eval-")
    home = Path(temp.name) / "home"
    home.mkdir(parents=True, exist_ok=True)
    if options.mode == "real":
        if options.library_home is None:
            temp.cleanup()
            raise DatasetError("real 模式必须提供 --library-home <Cubby 数据目录>")
        source_db = options.library_home / "data" / "library.db"
        if not source_db.is_file():
            temp.cleanup()
            raise FileNotFoundError(f"未找到素材库数据库：{source_db}")
        (home / "data").mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_db, home / "data" / "library.db")
        source_vocabulary = options.library_home / "config" / "vocabulary.json"
        if source_vocabulary.is_file():
            (home / "config").mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_vocabulary, home / "config" / "vocabulary.json")
    return temp, home


def _prepare_fixture(ctx: Any, models: dict[str, Any]) -> _Prepared:
    del models
    principal = host_principal()
    key_to_id = insert_fixture_assets(ctx, ObjectStore(ctx.objects_root), principal)
    if not ctx.services.vectors.wait_idle(900.0):
        raise TimeoutError("等待向量编码超时（900 秒）")
    ready, failed = _vector_counts(ctx.db_path)
    if failed:
        raise RuntimeError(f"存在向量编码失败记录：{failed}")
    meta_by_id = fixture_metadata()
    return _Prepared(
        meta_by_id=meta_by_id,
        resolve=lambda ref: ref if ref in key_to_id else None,
        id_to_ref={asset_id: ref for ref, asset_id in key_to_id.items()},
        library_media_types={str(meta["media_type"]) for meta in meta_by_id.values() if meta["status"] == "active"},
        library_signature=fixture_signature(),
        library_assets=len(meta_by_id),
        ready_vectors=ready,
        failed_vectors=failed,
    )


def _prepare_real(ctx: Any, models: dict[str, Any], library_home: Path) -> _Prepared:
    del models, library_home
    metadata = read_library_metadata(ctx.db_path)
    active = [meta for meta in metadata.values() if meta["status"] == "active"]
    ready, failed = _vector_counts(ctx.db_path)
    return _Prepared(
        meta_by_id=metadata,
        resolve=lambda ref: ref if ref in metadata else None,
        id_to_ref={},
        library_media_types={str(meta["media_type"]) for meta in active},
        library_signature=library_signature(metadata),
        library_assets=len(active),
        ready_vectors=ready,
        failed_vectors=failed,
    )


def _normalize_diagnostics(diagnostics: dict[str, Any], id_to_ref: dict[str, str]) -> dict[str, Any]:
    if not id_to_ref:
        return diagnostics
    candidates: dict[str, Any] = {}
    for asset_id, candidate in diagnostics.get("candidates", {}).items():
        ref = id_to_ref.get(asset_id, asset_id)
        candidates[ref] = {**candidate, "asset_id": ref}
    route_ranks = {
        route: {id_to_ref.get(asset_id, asset_id): rank for asset_id, rank in ranks.items()}
        for route, ranks in diagnostics.get("route_ranks", {}).items()
    }
    return {**diagnostics, "candidates": candidates, "route_ranks": route_ranks}


def _run_filters(ctx: Any, principal: Any, filter_cases: list[FilterCase]) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    leaks: list[dict[str, Any]] = []
    for case in filter_cases:
        payload: dict[str, Any] = {"limit": 20, **case.filters}
        if case.query:
            payload["query"] = case.query
        response = ctx.services.search.search(principal, payload)
        items = list(response.get("items", []))
        total = int(response.get("total", 0))
        violations = filter_case_violations(case, items, total)
        results.append(
            {
                "case_id": case.case_id,
                "query": case.query,
                "filters": case.filters,
                "total": total,
                "returned": len(items),
                "violations": violations,
            }
        )
        if violations:
            messages = "；".join(str(item["message"]) for item in violations)
            leaks.append({"case_id": case.case_id, "message": messages, "violations": violations})
    return {"cases": len(filter_cases), "leaks": leaks, "results": results}


def _top_entries(items: list[dict[str, Any]], id_to_ref: dict[str, str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for item in items[:10]:
        library_id = str(item["asset_id"])
        entries.append(
            {
                "asset_id": id_to_ref.get(library_id, library_id),
                "library_asset_id": library_id,
                "media_type": item.get("media_type"),
                "category": item.get("category"),
                "caption": item.get("caption"),
            }
        )
    return entries


def _run_queries(
    ctx: Any,
    principal: Any,
    cases: list[QueryCase],
    prepared: _Prepared,
    options: EvalOptions,
) -> tuple[list[dict[str, Any]], list[str]]:
    results: list[dict[str, Any]] = []
    stability_mismatches: list[str] = []
    for case in cases:
        payload: dict[str, Any] = {"query": case.query, "limit": options.limit, **case.filters}
        started = time.perf_counter()
        response, diagnostics = ctx.services.search.search_with_diagnostics(principal, payload)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        items = list(response.get("items", []))
        library_ids = [str(item["asset_id"]) for item in items]
        refs = [prepared.id_to_ref.get(asset_id, asset_id) for asset_id in library_ids]
        total = int(response.get("total", 0))
        metrics = case_metrics(case, refs, total)
        if options.check_stability:
            again = ctx.services.search.search(principal, payload)
            again_ids = [str(item["asset_id"]) for item in again.get("items", [])]
            if again_ids != library_ids:
                stability_mismatches.append(case.case_id)
        case_dict = {
            "case_id": case.case_id,
            "query": case.query,
            "difficulty": case.difficulty,
            "media": case.media,
            "source": case.source,
            "review_status": case.review_status,
            "filters": case.filters,
            "expected": {
                "must_hit": list(case.must_hit),
                "should_hit": list(case.should_hit),
                "must_not": list(case.must_not),
                "zero_hit": case.zero_hit,
            },
        }
        item = {
            "case": case_dict,
            "result": {
                "total": total,
                "zero_hit": total == 0,
                "top": _top_entries(items, prepared.id_to_ref),
                "notes": response.get("notes", []),
                "hint": response.get("hint"),
            },
            "metrics": metrics,
            "elapsed_ms": round(elapsed_ms, 2),
            "diagnostics": _normalize_diagnostics(diagnostics, prepared.id_to_ref),
        }
        attribution, detail = failure_analysis.attribute_failure(
            case, item, meta_by_id=prepared.meta_by_id, filters=case.filters
        )
        item["attribution"] = attribution
        if attribution is not None:
            item["failure_detail"] = detail
        results.append(item)
        if options.verbose:
            suffix = f" [{attribution}]" if attribution else ""
            print(
                f"[{case.case_id}] {case.query} → total={total} "
                f"HR@5={metrics['hit_rate_at_5']} R@10={metrics['recall_at_10']} MRR={metrics['mrr_at_10']}{suffix}",
                flush=True,
            )
    return results, stability_mismatches


def _load_snapshot(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("top10"), dict):
        raise DatasetError(f"快照文件格式不正确：{path}")
    return data


def _write_snapshot(path: Path, top10: dict[str, list[str]], *, mode: str, dataset_sha: str) -> None:
    write_json(
        path,
        {"schema": SNAPSHOT_SCHEMA, "mode": mode, "dataset_sha256": dataset_sha, "top10": top10},
    )


def _evaluate_baseline(
    groups: dict[str, Any], options: EvalOptions, dataset_sha: str, mode: str
) -> tuple[dict[str, Any] | None, list[str]]:
    if options.baseline_path is None or not options.baseline_path.is_file():
        return None, []
    baseline = report_mod.load_baseline(options.baseline_path)
    same_dataset = baseline.get("dataset_sha256") == dataset_sha and baseline.get("mode") == mode
    if not same_dataset:
        return (
            {
                "comparable": False,
                "source": options.baseline_path.name,
                "note": "数据集哈希或运行模式不同，仅展示不判回归",
                "deltas": [],
                "regressions": [],
            },
            [],
        )
    compared = compare_groups(groups, baseline["groups"], threshold=options.threshold)
    reasons = [
        f"基线回退：{item['group']}.{item['metric']} {item['baseline']:.4f}→{item['current']:.4f}"
        f"（阈值 -{options.threshold}）"
        for item in compared["regressions"]
    ]
    return (
        {"comparable": True, "source": options.baseline_path.name, "note": "同数据集、同模式", **compared},
        reasons,
    )


def _evaluate_snapshot(
    top10: dict[str, list[str]], options: EvalOptions, dataset_sha: str, mode: str
) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    if options.snapshot_path is None:
        return None, [], []
    saved = _load_snapshot(options.snapshot_path)
    reasons: list[str] = []
    warnings: list[str] = []
    if saved is None:
        if options.update_snapshot:
            _write_snapshot(options.snapshot_path, top10, mode=mode, dataset_sha=dataset_sha)
            return {"enabled": True, "updated": True, "changed": [], "added": [], "removed": []}, reasons, warnings
        warnings.append(f"快照文件不存在：{options.snapshot_path.name}（可用 --update-snapshot 生成）")
        return {"enabled": True, "updated": False, "changed": [], "added": [], "removed": []}, reasons, warnings
    compared = failure_analysis.compare_snapshot(saved["top10"], top10)
    if options.update_snapshot:
        _write_snapshot(options.snapshot_path, top10, mode=mode, dataset_sha=dataset_sha)
        return {"enabled": True, "updated": True, "changed": [], "added": [], "removed": []}, reasons, warnings
    if compared["changed"] or compared["removed"]:
        reasons.append(
            f"Top10 快照变化：{len(compared['changed'])} 条排名变化、{len(compared['removed'])} 条用例缺失"
            "（确认符合预期后用 --update-snapshot 更新）"
        )
    if compared["added"]:
        warnings.append(f"快照新增用例：{', '.join(compared['added'])}（可用 --update-snapshot 更新）")
    return {"enabled": True, "updated": False, **compared}, reasons, warnings


def _collect_gate_reasons(
    results: list[dict[str, Any]], filter_report: dict[str, Any] | None, checks: dict[str, list[str]]
) -> list[str]:
    reasons: list[str] = []
    if filter_report and filter_report["leaks"]:
        reasons.append(f"过滤合规泄漏：{len(filter_report['leaks'])} 条")
    confirmed = [item for item in results if item["case"]["review_status"] == "confirmed"]
    target_failures, _confirmed_groups = gates.confirmed_gate_failures(results)
    reasons.extend(target_failures)
    for item in confirmed:
        violations = item["metrics"].get("must_not_violations") or []
        if violations:
            reasons.append(f"{item['case']['case_id']} 命中 must_not：{', '.join(violations)}")
    for item in results:
        if item["case"]["review_status"] != "confirmed" and item["metrics"].get("must_not_violations"):
            checks["warnings"].append(
                f"{item['case']['case_id']} 命中 must_not（draft 仅警告）：{item['metrics']['must_not_violations']}"
            )
    return reasons


def _build_report(
    options: EvalOptions,
    *,
    started: float,
    prepared: _Prepared,
    models: dict[str, Any],
    queries_sha: str,
    filters_sha: str | None,
    results: list[dict[str, Any]],
    filter_report: dict[str, Any] | None,
    groups: dict[str, Any],
    checks: dict[str, list[str]],
    stability_mismatches: list[str],
    baseline: dict[str, Any] | None,
    snapshot: dict[str, Any] | None,
    gate_reasons: list[str],
    baseline_reasons: list[str],
    snapshot_reasons: list[str],
    selfcheck_failed: bool,
) -> dict[str, Any]:
    failures = [item for item in results if item.get("attribution")]
    reasons: list[str] = []
    if selfcheck_failed:
        code = EXIT_SELFCHECK
        reasons.append("自检失败，请先修正评测集或环境")
        reasons.extend(checks["errors"])
        if stability_mismatches:
            reasons.append(f"重跑稳定性不一致：{', '.join(stability_mismatches)}")
    elif gate_reasons:
        code = EXIT_GATE
        reasons.extend(gate_reasons)
    elif baseline_reasons or snapshot_reasons:
        code = EXIT_REGRESSION
        reasons.extend(baseline_reasons + snapshot_reasons)
    else:
        code = EXIT_OK
    label = "fail" if code else ("warnings" if checks["warnings"] else "pass")
    report_data: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
        "mode": options.mode,
        "commit": _git_commit(),
        "dataset": {
            "queries_file": options.queries_path.name,
            "queries_sha256": queries_sha,
            "filters_file": options.filters_path.name if options.filters_path else None,
            "filters_sha256": filters_sha,
        },
        "library_signature": prepared.library_signature,
        "library_assets": prepared.library_assets,
        "models": models,
        "config_snapshot": _config_snapshot(),
        "limit": options.limit,
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "vectors": {"ready": prepared.ready_vectors, "failed": prepared.failed_vectors},
        "groups": groups,
        "checks": checks,
        "failures": [
            {
                "case": item["case"],
                "result": item["result"],
                "metrics": item["metrics"],
                "attribution": item["attribution"],
                "failure_detail": item.get("failure_detail"),
            }
            for item in failures
        ],
        "failure_summary": failure_analysis.summarize_failures(failures),
        "filters": filter_report,
        "baseline": baseline,
        "snapshot": snapshot,
        "stability": {"checked": options.check_stability, "mismatches": stability_mismatches},
        "results": results,
        "verdict": {"code": code, "label": label, "reasons": reasons},
    }
    return report_data


def run_evaluation(options: EvalOptions) -> dict[str, Any]:
    started = time.perf_counter()
    if options.mode not in ("fixture", "real"):
        raise DatasetError(f"未知运行模式：{options.mode}")
    if options.limit <= 0:
        raise DatasetError("--limit 必须为正整数")
    if not options.models_from.is_dir():
        raise FileNotFoundError(f"模型目录不存在：{options.models_from}")
    missing_deps = missing_runtime_dependencies()
    if missing_deps:
        raise RuntimeError(
            f"缺少向量运行时依赖：{', '.join(missing_deps)}；请执行 pip install onnxruntime tokenizers numpy"
        )
    query_cases = load_query_cases(options.queries_path)
    filter_cases = load_filter_cases(options.filters_path) if options.filters_path else []
    queries_sha = file_sha256(options.queries_path)
    filters_sha = file_sha256(options.filters_path) if options.filters_path else None
    if options.filters_path and filters_sha is None:
        filters_sha = None
    temp, home = _prepare_workdir(options)
    try:
        ensure_models_dir(options.models_from)
        prepare_home_config(home, options.models_from, text_model=options.text_model, image_model=options.image_model)
        ctx = build_context(home, start_worker=options.mode == "fixture", start_maintenance=False)
        try:
            models = _check_models(ctx)
            prepared = (
                _prepare_fixture(ctx, models)
                if options.mode == "fixture"
                else _prepare_real(ctx, models, options.library_home)  # type: ignore[arg-type]
            )
            checks: dict[str, list[str]] = {"errors": [], "warnings": []}
            query_errors, query_warnings = selfcheck.check_query_cases(
                query_cases,
                meta_by_id=prepared.meta_by_id,
                resolve=prepared.resolve,
                library_media_types=prepared.library_media_types,
            )
            filter_errors, filter_warnings = selfcheck.check_filter_cases(filter_cases) if filter_cases else ([], [])
            checks["errors"].extend(query_errors + filter_errors)
            checks["warnings"].extend(query_warnings + filter_warnings)
            if checks["errors"]:
                report_data = _build_report(
                    options,
                    started=started,
                    prepared=prepared,
                    models=models,
                    queries_sha=queries_sha,
                    filters_sha=filters_sha,
                    results=[],
                    filter_report={"cases": len(filter_cases), "leaks": [], "results": []} if filter_cases else None,
                    groups={},
                    checks=checks,
                    stability_mismatches=[],
                    baseline=None,
                    snapshot=None,
                    gate_reasons=[],
                    baseline_reasons=[],
                    snapshot_reasons=[],
                    selfcheck_failed=True,
                )
                return _write_outputs(report_data, options)
            principal = host_principal()
            filter_report = _run_filters(ctx, principal, filter_cases) if filter_cases else None
            results, stability_mismatches = _run_queries(ctx, principal, query_cases, prepared, options)
            groups = group_results(results)
            checks["warnings"].extend(selfcheck.post_run_warnings(results, groups))
            gate_reasons = _collect_gate_reasons(results, filter_report, checks)
            baseline, baseline_reasons = _evaluate_baseline(groups, options, queries_sha, options.mode)
            top10 = failure_analysis.build_snapshot_map(results, prepared.id_to_ref)
            snapshot, snapshot_reasons, snapshot_warnings = _evaluate_snapshot(
                top10, options, queries_sha, options.mode
            )
            checks["warnings"].extend(snapshot_warnings)
            selfcheck_failed = bool(stability_mismatches)
            report_data = _build_report(
                options,
                started=started,
                prepared=prepared,
                models=models,
                queries_sha=queries_sha,
                filters_sha=filters_sha,
                results=results,
                filter_report=filter_report,
                groups=groups,
                checks=checks,
                stability_mismatches=stability_mismatches,
                baseline=baseline,
                snapshot=snapshot,
                gate_reasons=gate_reasons,
                baseline_reasons=baseline_reasons,
                snapshot_reasons=snapshot_reasons,
                selfcheck_failed=selfcheck_failed,
            )
            if selfcheck_failed:
                report_data["verdict"]["reasons"] = [
                    "重跑稳定性不一致，请排查检索是否依赖不稳定的数据状态",
                    f"不一致用例：{', '.join(stability_mismatches)}",
                ]
            return _write_outputs(report_data, options)
        finally:
            ctx.close()
    finally:
        temp.cleanup()


def _write_outputs(report_data: dict[str, Any], options: EvalOptions) -> dict[str, Any]:
    if options.write_baseline is not None:
        report_mod.save_baseline(report_data, options.write_baseline)
    if options.report_dir is not None:
        json_path, md_path = report_mod.write_report_files(
            report_data, options.report_dir, prefix=options.report_prefix
        )
        report_data["report_files"] = {"json": str(json_path), "md": str(md_path)}
    return report_data
