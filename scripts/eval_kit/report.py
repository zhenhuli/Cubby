"""评测报告：Markdown 渲染、JSON 归档与紧凑基线读写（docs/05 §2）。"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

from scripts.eval_kit.dataset import read_json, write_json

REPORT_SCHEMA = "cubby-eval-report-1"
BASELINE_SCHEMA = "cubby-eval-baseline-1"
_FAILURE_LIMIT_PER_CASE = 5


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.4f}"
    if value is None:
        return "-"
    return str(value)


def _metric_table(groups: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        "| 分组 | 用例数 | HitRate@5 | Recall@10 | MRR@10 | nDCG@10 | 负例通过率 | P95(ms) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, group in groups.items():
        lines.append(
            f"| {name} | {group.get('n', 0)} | {_fmt(group.get('hit_rate_at_5'))} | "
            f"{_fmt(group.get('recall_at_10'))} | {_fmt(group.get('mrr_at_10'))} | "
            f"{_fmt(group.get('ndcg_at_10'))} | {_fmt(group.get('negative_pass_rate'))} | {_fmt(group.get('p95_ms'))} |"
        )
    return lines


def _failure_lines(failures: list[dict[str, Any]]) -> list[str]:
    if not failures:
        return ["无失败用例。"]
    lines: list[str] = []
    for item in failures[:_FAILURE_LIMIT_PER_CASE]:
        case = item["case"]
        lines.append(f"### {case['case_id']}：{case['query']}")
        lines.append(
            f"- 难度/媒体：{case['difficulty']} / {case['media']}；归因：`{item.get('attribution') or 'unknown'}`"
        )
        expected = case.get("expected", {})
        lines.append(f"- 期望：{json.dumps(expected, ensure_ascii=False)}")
        metrics = item["metrics"]
        lines.append(
            f"- 指标：Hit@5={_fmt(metrics.get('hit_rate_at_5'))}，Recall@10={_fmt(metrics.get('recall_at_10'))}，"
            f"MRR={_fmt(metrics.get('mrr_at_10'))}，must_not 违规={metrics.get('must_not_violations', [])}"
        )
        tops = item["result"]["top"]
        top_text = "、".join(
            f"{entry.get('ref') or entry.get('asset_id')}({entry.get('media_type')})" for entry in tops[:5]
        )
        lines.append(f"- 返回 Top5：{top_text or '零命中'}")
        detail = item.get("failure_detail")
        if detail:
            lines.append(f"- 定位：{detail}")
        lines.append("")
    return lines


def render_markdown(report: dict[str, Any]) -> str:
    dataset = report.get("dataset", {})
    verdict = report.get("verdict", {})
    lines = [
        "# Cubby 检索评测报告",
        "",
        f"- 生成时间：{report.get('created_at')}",
        f"- 模式：`{report.get('mode')}`；库签名：`{str(report.get('library_signature', ''))[:12]}`，"
        f"提交：`{report.get('commit', '')}`",
        f"- 数据集：`{dataset.get('queries_file')}`（`{str(dataset.get('queries_sha256', ''))[:12]}`）",
        f"- 结论：`{verdict.get('label')}`（exit={verdict.get('code')}）",
    ]
    for reason in verdict.get("reasons", []):
        lines.append(f"  - {reason}")
    checks = report.get("checks", {})
    lines.extend(["", "## 自检", ""])
    for warning in checks.get("warnings", []):
        lines.append(f"- 警告：{warning}")
    for error in checks.get("errors", []):
        lines.append(f"- 错误：{error}")
    if not checks.get("warnings") and not checks.get("errors"):
        lines.append("- 全部通过。")
    lines.extend(["", "## 指标", ""])
    lines.extend(_metric_table(report.get("groups", {})))
    baseline = report.get("baseline")
    lines.extend(["", "## 基线对比", ""])
    if not baseline:
        lines.append("未配置基线。")
    else:
        lines.append(f"- 可比：`{baseline.get('comparable')}`；说明：{baseline.get('note', '-')}")
        for delta in baseline.get("deltas", []):
            sign = "+" if delta["delta"] >= 0 else ""
            lines.append(
                f"- {delta['group']}.{delta['metric']}：{delta['baseline']:.4f} → {delta['current']:.4f} "
                f"（{sign}{delta['delta']:.4f}）"
            )
        if not baseline.get("deltas"):
            lines.append("- 无同组基线数据。")
    snapshot = report.get("snapshot")
    lines.extend(["", "## Top10 快照", ""])
    if not snapshot or not snapshot.get("enabled"):
        lines.append("未启用快照对比。")
    elif snapshot.get("changed") or snapshot.get("added") or snapshot.get("removed"):
        lines.append(f"- 变化用例：{', '.join(snapshot.get('changed', [])) or '-'}")
        lines.append(f"- 新增用例：{', '.join(snapshot.get('added', [])) or '-'}")
        lines.append(f"- 移除用例：{', '.join(snapshot.get('removed', [])) or '-'}")
    else:
        lines.append("- 与快照一致。")
    filters = report.get("filters")
    if filters is not None:
        lines.extend(["", "## 过滤合规", ""])
        lines.append(f"- 用例数：{filters.get('cases', 0)}；泄漏：{len(filters.get('leaks', []))}")
        for leak in filters.get("leaks", []):
            lines.append(f"- {leak.get('case_id')}：{leak.get('message')}")
    failures = report.get("failures", [])
    lines.extend(["", "## 失败用例", ""])
    lines.extend(_failure_lines(failures))
    return "\n".join(lines).strip() + "\n"


def safe_timestamp(created_at: str | None = None) -> str:
    raw = created_at or dt.datetime.now(dt.UTC).isoformat()
    digits = re.sub(r"[^0-9]", "", raw)
    return digits[:14] or "report"


def write_report_files(report: dict[str, Any], report_dir: Path, prefix: str = "eval") -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{prefix}-{safe_timestamp(report.get('created_at'))}"
    json_path = report_dir / f"{stem}.json"
    md_path = report_dir / f"{stem}.md"
    write_json(json_path, report)
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def compact_baseline(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": BASELINE_SCHEMA,
        "created_at": report.get("created_at"),
        "mode": report.get("mode"),
        "dataset_sha256": report.get("dataset", {}).get("queries_sha256"),
        "library_signature": report.get("library_signature"),
        "models": report.get("models"),
        "groups": report.get("groups", {}),
    }


def save_baseline(report: dict[str, Any], path: Path) -> None:
    write_json(path, compact_baseline(report))


def load_baseline(path: Path) -> dict[str, Any]:
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("groups"), dict):
        raise ValueError(f"基线文件格式不正确：{path}")
    return data


def summary_lines(report: dict[str, Any]) -> list[str]:
    overall = report.get("groups", {}).get("overall", {})
    verdict = report.get("verdict", {})
    lines = [
        f"模式：{report.get('mode')}；资产 {report.get('library_assets')} 条；查询 {overall.get('n', 0)} 条；"
        f"Hit@5={_fmt(overall.get('hit_rate_at_5'))} Recall@10={_fmt(overall.get('recall_at_10'))} "
        f"MRR@10={_fmt(overall.get('mrr_at_10'))} nDCG@10={_fmt(overall.get('ndcg_at_10'))} "
        f"负例通过率={_fmt(overall.get('negative_pass_rate'))}；耗时 {report.get('elapsed_seconds')}s",
        f"结论：{verdict.get('label')}（exit={verdict.get('code')}）",
    ]
    for reason in verdict.get("reasons", []):
        lines.append(f"  - {reason}")
    return lines
