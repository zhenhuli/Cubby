"""Cubby 打标质量评测 CLI：fixture 合成集 / real 真实库只读金标（docs/05 §2）。"""

from __future__ import annotations

import argparse
import datetime as dt
import json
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
    render_tagging_markdown,
    tagging_gate_failures,
)

FIXTURE_DIR = ROOT / "tests" / "eval" / "fixtures"
TAGGING_SCHEMA = "cubby-tagging-report-1"


def _git_commit() -> str:
    import os
    import subprocess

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


def _load_real_actual(args: argparse.Namespace) -> tuple[list[dict[str, Any]], str, str]:
    if args.actual:
        actual_path = Path(args.actual).expanduser()
        if not actual_path.is_file():
            raise FileNotFoundError(f"实际结果文件不存在：{actual_path}")
        rows = read_jsonl(actual_path)
        return rows, f"actual:{actual_path.name}", file_sha256(actual_path)
    if not args.library_home:
        raise DatasetError("real 模式必须提供 --library-home <Cubby 数据目录> 或 --actual <JSONL>")
    home = Path(args.library_home).expanduser()
    db_path = home / "data" / "library.db"
    if not db_path.is_file():
        raise FileNotFoundError(f"未找到素材库数据库：{db_path}")
    metadata = read_library_metadata(db_path)
    return export_tagging_actual(metadata), library_signature(metadata), "library.db"


def run_tagging_eval(args: argparse.Namespace) -> dict[str, Any]:
    cases_path = Path(args.cases).expanduser() if args.cases else FIXTURE_DIR / "tagging_cases.jsonl"
    if not cases_path.is_file():
        raise FileNotFoundError(f"打标金标文件不存在：{cases_path}")
    cases = load_tagging_cases(cases_path)
    if not cases:
        raise DatasetError("打标金标为空")
    if args.mode == "fixture":
        actual_rows, library_sig, library_label = _fixture_actual()
    else:
        actual_rows, library_sig, library_label = _load_real_actual(args)
    evaluated = evaluate_tagging(cases, actual_rows)
    checks: dict[str, list[str]] = {"errors": [], "warnings": []}
    if evaluated["summary"]["draft"]:
        checks["warnings"].append(f"包含 {evaluated['summary']['draft']} 条 draft 金标；目标线门禁仅对 confirmed 生效")
    if not evaluated["summary"]["confirmed"]:
        checks["warnings"].append("没有 confirmed 金标，本次仅输出观测指标，不执行目标线门禁")
    gate_failures = tagging_gate_failures(evaluated)
    code = 1 if gate_failures else 0
    label = "fail" if code else ("warnings" if checks["warnings"] else "pass")
    report: dict[str, Any] = {
        "schema": TAGGING_SCHEMA,
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
        "mode": args.mode,
        "commit": _git_commit(),
        "dataset": {
            "cases_file": cases_path.name,
            "cases_sha256": file_sha256(cases_path),
            "library_signature": library_sig,
            "library_label": library_label,
        },
        "checks": checks,
        "verdict": {"code": code, "label": label, "reasons": gate_failures},
        **evaluated,
    }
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cubby 打标质量评测（标签/分类/属性/描述）")
    parser.add_argument("--mode", choices=("fixture", "real"), default="fixture")
    parser.add_argument(
        "--cases", default=None, help="打标金标 JSONL（fixture 默认 tests/eval/fixtures/tagging_cases.jsonl）"
    )
    parser.add_argument("--actual", default=None, help="实际打标结果 JSONL（real 模式可替代 --library-home）")
    parser.add_argument("--library-home", default=None, help="real 模式只读读取的 Cubby 数据目录")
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
        overall = report["groups"].get("overall", {})
        print(
            f"打标评测（{report['mode']}）：{overall.get('n', 0)} 条；"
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
    return int(report["verdict"]["code"])


if __name__ == "__main__":
    raise SystemExit(main())
