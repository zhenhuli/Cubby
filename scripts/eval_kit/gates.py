"""目标线门禁：按难度检查 confirmed 用例的指标下限（docs/05 §2，D-097）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from scripts.eval_kit.metrics import case_field, group_results

# (hit_rate_at_5, recall_at_10, mrr_at_10, ndcg_at_10)；negative 通过率单独按 1.00 全量检查。
TARGETS: dict[str, dict[str, float]] = {
    "easy": {"hit_rate_at_5": 0.95, "recall_at_10": 0.95, "mrr_at_10": 0.80, "ndcg_at_10": 0.80},
    "medium": {"hit_rate_at_5": 0.85, "recall_at_10": 0.85, "mrr_at_10": 0.65, "ndcg_at_10": 0.65},
    "hard": {"hit_rate_at_5": 0.65, "recall_at_10": 0.70, "mrr_at_10": 0.45, "ndcg_at_10": 0.50},
}
NEGATIVE_PASS_FLOOR = 1.0
MIN_GROUP_CASES = 5


def _case_expected_refs(case: Any, key: str) -> list[str]:
    if isinstance(case, Mapping):
        expected = case.get("expected") or {}
        raw = expected.get(key) if isinstance(expected, Mapping) else None
    else:
        raw = getattr(case, key, ())
    return [str(ref) for ref in (raw or ())]


def _must_hit_top10_misses(confirmed: Sequence[Mapping[str, Any]]) -> list[str]:
    failures: list[str] = []
    for item in confirmed:
        case = item["case"]
        if case_field(item, "difficulty") == "negative":
            continue
        must_hit = _case_expected_refs(case, "must_hit")
        if not must_hit:
            continue
        top = item.get("result", {}).get("top") or []
        top_ids = {str(entry.get("asset_id")) for entry in top[:10] if isinstance(entry, Mapping)}
        if not (set(must_hit) & top_ids):
            case_id = str(case.get("case_id") if isinstance(case, Mapping) else getattr(case, "case_id", "?"))
            failures.append(f"{case_id} 关键用例回退：must_hit 在 Top10 全部漏失（{', '.join(must_hit)}）")
    return failures


def confirmed_gate_failures(results: Sequence[Mapping[str, Any]]) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """仅对 review_status=confirmed 用例执行门禁：负例 1.00 零容忍、单条 must_hit 漏失与难度组目标线。"""
    confirmed = [item for item in results if case_field(item, "review_status") == "confirmed"]
    groups = group_results(confirmed)
    failures: list[str] = []
    if not confirmed:
        return failures, groups
    negative_group = groups.get("difficulty:negative")
    if negative_group and int(negative_group.get("negative_n", 0)) > 0:
        value = negative_group.get("negative_pass_rate")
        if isinstance(value, (int, float)) and value < NEGATIVE_PASS_FLOOR - 1e-9:
            failures.append(
                f"difficulty:negative.negative_pass_rate={value:.4f} 低于零容忍目标线 {NEGATIVE_PASS_FLOOR:.2f}"
                f"（n={negative_group['n']}，confirmed 负例不允许误报）"
            )
    failures.extend(_must_hit_top10_misses(confirmed))
    for difficulty in ("easy", "medium", "hard"):
        thresholds = TARGETS[difficulty]
        key = f"difficulty:{difficulty}"
        group = groups.get(key)
        if not group or int(group.get("n", 0)) < MIN_GROUP_CASES:
            continue
        for metric, floor in thresholds.items():
            value = group.get(metric)
            if isinstance(value, (int, float)) and value < floor - 1e-9:
                failures.append(f"{key}.{metric}={value:.4f} 低于目标线 {floor:.2f}（n={group['n']}）")
    return failures, groups
