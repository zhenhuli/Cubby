"""Cubby 检索评测 CLI：fixture 合成回归集与 real 真实库评测（docs/05 §2）。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cubby_library import runtime  # noqa: E402
from cubby_library.errors import CubbyError  # noqa: E402
from scripts.eval_kit import report as report_mod  # noqa: E402
from scripts.eval_kit.dataset import DatasetError  # noqa: E402
from scripts.eval_kit.runner import EvalOptions, run_evaluation  # noqa: E402

FIXTURE_DIR = ROOT / "tests" / "eval" / "fixtures"


def _default_models_from() -> Path | None:
    configured = os.environ.get("CUBBY_EVAL_MODELS_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    try:
        return runtime.resolve_home() / "models"
    except CubbyError:
        return None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Cubby 素材库检索评测（合成回归集 / 真实库评测）")
    parser.add_argument(
        "--mode", choices=("fixture", "real"), default="fixture", help="fixture=合成库，real=真实库副本"
    )
    parser.add_argument(
        "--models-from",
        default=None,
        help="包含文本/图像模型子目录的 models 目录（默认 CUBBY_EVAL_MODELS_DIR，其次当前环境数据目录下 models）",
    )
    parser.add_argument(
        "--queries", default=None, help="查询评测集 JSONL 路径（fixture 默认 tests/eval/fixtures/queries.jsonl）"
    )
    parser.add_argument(
        "--filters", default=None, help="过滤合规集 JSONL 路径（fixture 默认 tests/eval/fixtures/filters.jsonl）"
    )
    parser.add_argument(
        "--library-home", default=None, help="real 模式的 Cubby 数据目录（只读复制 library.db，不写原库）"
    )
    parser.add_argument("--text-model", default=None, help="覆盖文本模型名")
    parser.add_argument("--image-model", default=None, help="覆盖图像模型名")
    parser.add_argument("--baseline", default=None, help="紧凑基线 JSON 路径（只与同数据集/同模式的基线比较）")
    parser.add_argument("--snapshot", default=None, help="Top10 快照 JSON 路径")
    parser.add_argument("--update-baseline", action="store_true", help="写入/更新基线文件（需解析到 --baseline 路径）")
    parser.add_argument(
        "--update-snapshot", action="store_true", help="写入/更新 Top10 快照（需解析到 --snapshot 路径）"
    )
    parser.add_argument("--no-baseline", action="store_true", help="本次不做基线对比")
    parser.add_argument("--no-snapshot", action="store_true", help="本次不做快照对比")
    parser.add_argument("--no-stability", action="store_true", help="跳过每条查询重跑一致性检查")
    parser.add_argument("--report-dir", default=None, help="输出 JSON+Markdown 报告的目录")
    parser.add_argument("--report-prefix", default="eval", help="报告文件名前缀")
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.05,
        help="旧格式基线（无 per_case）回归判定阈值；新基线默认用配对 bootstrap 95% CI",
    )
    parser.add_argument(
        "--slice",
        action="store_true",
        dest="slice_mode",
        help="专项切片模式（如文件名盲测/字面切片）：缺少负例或未覆盖全库媒体类型仅警告，其余门禁照常",
    )
    parser.add_argument(
        "--vector-coverage-min",
        type=float,
        default=0.995,
        help="所选模型新鲜向量最低覆盖率（默认 0.995，不足则报错退出，拒绝纯词法冒充语义评测）",
    )
    parser.add_argument("--limit", type=int, default=10, help="每个查询取前 K 条（默认 10）")
    parser.add_argument("--json", action="store_true", help="只输出 JSON 结果（不打印过程与摘要）")
    parser.add_argument("--quiet", action="store_true", help="不打印逐条过程")
    return parser


def _resolve_paths(args: argparse.Namespace) -> dict[str, Path | None]:
    if args.mode == "fixture":
        queries = Path(args.queries) if args.queries else FIXTURE_DIR / "queries.jsonl"
        filters = Path(args.filters) if args.filters else FIXTURE_DIR / "filters.jsonl"
        baseline = Path(args.baseline) if args.baseline else FIXTURE_DIR / "baseline.json"
        snapshot = Path(args.snapshot) if args.snapshot else FIXTURE_DIR / "snapshot.json"
    else:
        if not args.queries:
            raise DatasetError("real 模式必须提供 --queries <真实库查询评测集.jsonl>")
        queries = Path(args.queries)
        filters = Path(args.filters) if args.filters else None
        baseline = Path(args.baseline) if args.baseline else None
        snapshot = Path(args.snapshot) if args.snapshot else None
    if not queries.is_file():
        raise FileNotFoundError(f"查询评测集不存在：{queries}")
    if filters is not None and not filters.is_file():
        if args.filters:
            raise FileNotFoundError(f"过滤合规集不存在：{filters}")
        filters = None
    return {
        "queries": queries,
        "filters": filters,
        "baseline": None if args.no_baseline else baseline,
        "snapshot": None if args.no_snapshot else snapshot,
    }


def _print_summary(report_data: dict) -> None:
    for line in report_mod.summary_lines(report_data):
        print(line)
    checks = report_data.get("checks", {})
    for warning in checks.get("warnings", []):
        print(f"  [warning] {warning}")
    summary = report_data.get("failure_summary") or {}
    if summary:
        print("失败归因：" + "，".join(f"{key}={value}" for key, value in sorted(summary.items())))
    files = report_data.get("report_files")
    if files:
        print(f"报告：{files['json']}；{files['md']}")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    raw_models = args.models_from or _default_models_from()
    if raw_models is None:
        print(
            "错误：未解析到模型目录，请设置 CUBBY_EVAL_MODELS_DIR、先执行 cubby home set <目录>，"
            "或显式传入 --models-from <目录>",
            file=sys.stderr,
        )
        return 2
    try:
        paths = _resolve_paths(args)
        if args.mode == "real" and not args.library_home:
            raise DatasetError("real 模式必须提供 --library-home <Cubby 数据目录>")
        if args.update_baseline and paths["baseline"] is None:
            raise DatasetError("--update-baseline 需要可解析的 --baseline 路径")
        if args.update_snapshot and paths["snapshot"] is None:
            raise DatasetError("--update-snapshot 需要可解析的 --snapshot 路径")
        options = EvalOptions(
            mode=args.mode,
            models_from=Path(raw_models).expanduser(),
            queries_path=paths["queries"],  # type: ignore[arg-type]
            filters_path=paths["filters"],
            library_home=Path(args.library_home).expanduser() if args.library_home else None,
            text_model=args.text_model,
            image_model=args.image_model,
            baseline_path=paths["baseline"],
            snapshot_path=paths["snapshot"],
            update_snapshot=bool(args.update_snapshot),
            check_stability=not args.no_stability,
            report_dir=Path(args.report_dir).expanduser() if args.report_dir else None,
            report_prefix=args.report_prefix,
            write_baseline=paths["baseline"] if args.update_baseline else None,
            threshold=args.threshold,
            limit=args.limit,
            verbose=not (args.json or args.quiet),
            slice_mode=bool(args.slice_mode),
            vector_coverage_min=args.vector_coverage_min,
        )
        report_data = run_evaluation(options)
    except (DatasetError, FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report_data, ensure_ascii=False, indent=2))
    else:
        _print_summary(report_data)
    return int(report_data["verdict"]["code"])


if __name__ == "__main__":
    raise SystemExit(main())
