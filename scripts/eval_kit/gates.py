"""目标线门禁：按难度检查 confirmed 用例的指标下限（docs/05 §2）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from scripts.eval_kit.metrics import case_field, group_results

# (hit_rate_at_5, recall_at_10, mrr_at_10, ndcg_at_10)；负例只有 negative_pass_rate。
TARGETS: dict[str, dict[str, float]] = {
    "easy": {"hit_rate_at_5": 0.95, "recall_at_10": 0.95, "mrr_at_10": 0.80, "ndcg_at_10": 0.80},
    "medium": {"hit_rate_at_5": 0.85, "recall_at_10": 0.85, "mrr_at_10": 0.65, "ndcg_at_10": 0.65},
    "hard": {"hit_rate_at_5": 0.65, "recall_at_10": 0.70, "mrr_at_10": 0.45, "ndcg_at_10": 0.50},
    "negative": {"negative_pass_rate": 0.95},
}
MIN_GROUP_CASES = 5


def confirmed_gate_failures(results: Sequence[Mapping[str, Any]]) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """只对 review_status=confirmed 且组内用例数 >=5 的分组执行目标线门禁。"""
    confirmed = [item for item in results if case_field(item, "review_status") == "confirmed"]
    groups = group_results(confirmed)
    failures: list[str] = []
    if not confirmed:
        return failures, groups
    for difficulty, thresholds in TARGETS.items():
        key = f"difficulty:{difficulty}"
        group = groups.get(key)
        if not group or int(group.get("n", 0)) < MIN_GROUP_CASES:
            continue
        for metric, floor in thresholds.items():
            value = group.get(metric)
            if isinstance(value, (int, float)) and value < floor - 1e-9:
                failures.append(f"{key}.{metric}={value:.4f} 低于目标线 {floor:.2f}（n={group['n']}）")
    return failures, groups
