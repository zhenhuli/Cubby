"""Cubby 打标对照与元数据完整度 CLI：fixture 入库保真 / real 独立对照 / real 元数据完整度（docs/05 §2，D-097）。"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cubby_library.auth.principal import host_principal  # noqa: E402
from cubby_library.interfaces.context import build_context  # noqa: E402
from cubby_library.storage.objects import ObjectStore  # noqa: E402
from scripts.eval_kit.dataset import (  # noqa: E402
    DatasetError,
    TaggingCase,
    file_sha256,
    load_tagging_cases,
    read_jsonl,
    write_json,
)
from scripts.eval_kit.library_ops import (  # noqa: E402
    export_tagging_actual,
    fixture_signature,
    insert_fixture_assets,
    library_signature,
    read_library_metadata,
)
from scripts.eval_kit.report import safe_timestamp  # noqa: E402
from scripts.eval_kit.tagging import (  # noqa: E402
    evaluate_tagging,
    metadata_completeness,
    render_tagging_markdown,
    self_export_ratio,
    tagging_gate_failures,
)

FIXTURE_DIR = ROOT / "tests" / "eval" / "fixtures"
TAGGING_SCHEMA = "cubby-tagging-report-1"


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


def _load_cases(raw_path: str | None) -> tuple[list[TaggingCase], Path]:
    cases_path = Path(raw_path).expanduser() if raw_path else FIXTURE_DIR / "tagging_cases.jsonl"
    if not cases_path.is_file():
        raise FileNotFoundError(f"打标金标文件不存在：{cases_path}")
    cases = load_tagging_cases(cases_path)
    if not cases:
        raise DatasetError("打标金标为空")
    return cases, cases_path


def _fixture_actual() -> tuple[list[dict[str, Any]], str, str]:
    with tempfile.TemporaryDirectory(prefix="cubby-tag-eval-") as directory:
        home = Path(directory) / "home"
        (home / "config").mkdir(parents=True, exist_ok=True)
        (home / "data").mkdir(parents=True, exist_ok=True)
        (home / "config" / "cubby.json").write_text(
            json.dumps({"server": {"open_browser": False}, "vector": {"mode": "off"}}, ensure_ascii=False),
            encoding="utf-8",
        )
        ctx = build_context(home, start_worker=False, start_maintenance=False)
        try:
            key_to_id = insert_fixture_assets(ctx, ObjectStore(ctx.objects_root), host_principal())
            metadata = read_library_metadata(ctx.db_path)
        finally:
            ctx.close()
        return export_tagging_actual(metadata, key_to_id), fixture_signature(), "fixture"


def _real_metadata(library_home: str | None) -> tuple[dict[str, dict[str, Any]], str]:
    if not library_home:
        raise DatasetError("real 模式未提供 --actual 时必须提供 --library-home <Cubby 数据目录> 以检查元数据完整度")
    db_path = Path(library_home).expanduser() / "data" / "library.db"
    if not db_path.is_file():
        raise FileNotFoundError(f"未找到素材库数据库：{db_path}")
    metadata = read_library_metadata(db_path)
    return metadata, library_signature(metadata)


def _draft_warnings(evaluated: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    if evaluated["summary"]["draft"]:
        warnings.append(f"包含 {evaluated['summary']['draft']} 条 draft 金标；目标线门禁仅对 confirmed 生效")
    if not evaluated["summary"]["confirmed"]:
        warnings.append("没有 confirmed 金标，本次仅输出观测指标，不执行目标线门禁")
    return warnings


def _verdict(gate_failures: list[str], warnings: list[str]) -> dict[str, Any]:
    code = 1 if gate_failures else 0
    return {"code": code, "label": "fail" if code else ("warnings" if warnings else "pass"), "reasons": gate_failures}


def _base_report(args: argparse.Namespace, mode_label: str, dataset: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": TAGGING_SCHEMA,
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
        "mode": args.mode,
        "mode_label": mode_label,
        "commit": _git_commit(),
        "dataset": dataset,
    }


def _run_fixture(args: argparse.Namespace) -> dict[str, Any]:
    cases, cases_path = _load_cases(args.cases)
    actual_rows, library_sig, library_label = _fixture_actual()
    evaluated = evaluate_tagging(cases, actual_rows)
    warnings = _draft_warnings(evaluated)
    checks = {"errors": [], "warnings": warnings}
    report = _base_report(
        args,
        "fixture_roundtrip",
        {
            "cases_file": cases_path.name,
            "cases_sha256": file_sha256(cases_path),
            "library_signature": library_sig,
            "library_label": library_label,
        },
    )
    report["checks"] = checks
    report["verdict"] = _verdict(tagging_gate_failures(evaluated), warnings)
    report.update(evaluated)
    return report


def _run_real_completeness(args: argparse.Namespace) -> dict[str, Any]:
    metadata, library_sig = _real_metadata(args.library_home)
    active = {aid: meta for aid, meta in metadata.items() if meta.get("status") == "active"}
    completeness = metadata_completeness(export_tagging_actual(active))
    report = _base_report(
        args,
        "metadata_quality",
        {
            "cases_file": None,
            "cases_sha256": None,
            "library_signature": library_sig,
            "library_label": "library.db (metadata_quality only)",
        },
    )
    report["checks"] = {
        "errors": [],
        "warnings": [
            "未提供独立 --actual：本次仅做元数据完整度检查（metadata_quality），"
            "对照准确率指标均为 null，不执行打标准确率门禁"
        ],
    }
    report["verdict"] = {"code": 0, "label": "pass", "reasons": []}
    report.update(completeness)
    return report


def _run_real_comparison(args: argparse.Namespace) -> dict[str, Any]:
    actual_path = Path(args.actual).expanduser()
    if not actual_path.is_file():
        raise FileNotFoundError(f"实际结果文件不存在：{actual_path}")
    actual_rows = read_jsonl(actual_path)
    cases, cases_path = _load_cases(args.cases)
    library_sig = ""
    library_label = f"actual:{actual_path.name}"
    if args.library_home:
        metadata, library_sig = _real_metadata(args.library_home)
        matched, ratio = self_export_ratio(metadata, actual_rows)
        if matched >= 3 and ratio >= 0.95:
            raise DatasetError(
                f"--actual 与 --library-home 当前库元数据导出高度雷同（匹配 {matched} 条中 {ratio:.1%} 完全一致），"
                "属于自我导出复制文件，拒绝冒充打标准确率；请提供 Agent 盲看原素材产出的独立 --actual"
            )
        library_label = f"{library_sig[:12]}+{actual_path.name}"
    else:
        library_sig = library_label
    evaluated = evaluate_tagging(cases, actual_rows)
    warnings = _draft_warnings(evaluated)
    report = _base_report(
        args,
        "independent_comparison",
        {
            "cases_file": cases_path.name,
            "cases_sha256": file_sha256(cases_path),
            "library_signature": library_sig,
            "library_label": library_label,
        },
    )
    report["checks"] = {"errors": [], "warnings": warnings}
    report["verdict"] = _verdict(tagging_gate_failures(evaluated), warnings)
    report.update(evaluated)
    return report


def run_tagging_eval(args: argparse.Namespace) -> dict[str, Any]:
    if args.mode == "fixture":
        report = _run_fixture(args)
    elif args.actual:
        report = _run_real_comparison(args)
    else:
        report = _run_real_completeness(args)
    if args.report_dir:
        report_dir = Path(args.report_dir).expanduser()
        report_dir.mkdir(parents=True, exist_ok=True)
        stem = f"tagging-{safe_timestamp(report['created_at'])}"
        json_path = report_dir / f"{stem}.json"
        md_path = report_dir / f"{stem}.md"
        write_json(json_path, report)
        md_path.write_text(render_tagging_markdown(report, verdict=report["verdict"]), encoding="utf-8")
        report["report_files"] = {"json": str(json_path), "md": str(md_path)}
    return report


def _print_summary(report: dict[str, Any]) -> None:
    if report.get("mode_label") == "metadata_quality":
        print(
            f"元数据完整度检查（非打标准确率）：{report.get('n', 0)} 条活跃资产；"
            f"描述≥80字={report.get('description_ge_80_rate')} 标签≥3={report.get('tags_ge_3_rate')} "
            f"关键词非空={report.get('extra_keywords_nonempty_rate')} "
            f"属性非空={report.get('attributes_nonempty_rate')} "
            f"voice逐字稿非空={report.get('voice_transcript_nonempty_rate')}"
        )
        print("对照准确率指标（P/R/F1/分类/属性召回）均为 null，未计算。")
    else:
        overall = report["groups"].get("overall", {})
        print(
            f"打标对照评测（{report.get('mode_label')}，{report['mode']}）：{overall.get('n', 0)} 条；"
            f"标签 P={overall.get('tag_precision')} R={overall.get('tag_recall')} F1={overall.get('tag_f1')} "
            f"额外率={overall.get('extra_rate')} 分类准确率={overall.get('category_accuracy')} "
            f"属性召回={overall.get('attribute_recall')} 禁用词违规={overall.get('forbidden_violations')}"
        )
    print(f"结论：{report['verdict']['label']}（exit={report['verdict']['code']}）")
    for reason in report["verdict"]["reasons"]:
        print(f"  - {reason}")
    for warning in report["checks"]["warnings"]:
        print(f"  [warning] {warning}")
    files = report.get("report_files")
    if files:
        print(f"报告：{files['json']}；{files['md']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Cubby 打标对照与元数据完整度检查（D-097 起不再支持库元数据自比出准确率）"
    )
    parser.add_argument("--mode", choices=("fixture", "real"), default="fixture")
    parser.add_argument(
        "--cases", default=None, help="打标金标 JSONL（fixture 默认 tests/eval/fixtures/tagging_cases.jsonl）"
    )
    parser.add_argument("--actual", default=None, help="独立打标结果 JSONL（real 模式计算对照 P/R/F1 时必须显式提供）")
    parser.add_argument(
        "--library-home", default=None, help="real 模式只读读取的 Cubby 数据目录（用于自比防护校验或元数据完整度检查）"
    )
    parser.add_argument("--report-dir", default=None, help="输出 JSON+Markdown 报告的目录")
    parser.add_argument("--json", action="store_true", help="只输出 JSON 结果")
    args = parser.parse_args(argv)
    try:
        report = run_tagging_eval(args)
    except (DatasetError, FileNotFoundError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_summary(report)
    return int(report["verdict"]["code"])


if __name__ == "__main__":
    raise SystemExit(main())
