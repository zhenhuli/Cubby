"""检索/过滤评测指标与基线对比（口径见 docs/05 §2）。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from scripts.eval_kit.dataset import FilterCase, QueryCase

REGRESSION_GROUP_MIN_CASES = 5
DEFAULT_REGRESSION_THRESHOLD = 0.05
POSITIVE_METRICS = ("hit_rate_at_5", "recall_at_10", "mrr_at_10", "ndcg_at_10")


def case_field(item: Mapping[str, Any], name: str) -> Any:
    """用例在运行期可能是 QueryCase 或报告中的 dict，统一读取字段。"""
    case = item["case"]
    return case[name] if isinstance(case, Mapping) else getattr(case, name)


def _gain(grade: int) -> float:
    return float((2**grade) - 1)


def _ndcg_at_10(relevant: Mapping[str, int], ranked: Sequence[str]) -> float:
    if not relevant:
        return 0.0
    dcg = 0.0
    for index, asset_id in enumerate(ranked[:10], 1):
        grade = relevant.get(asset_id, 0)
        if grade > 0:
            dcg += _gain(grade) / math.log2(index + 1)
    ideal_grades = sorted(relevant.values(), reverse=True)[:10]
    idcg = sum(_gain(grade) / math.log2(index + 1) for index, grade in enumerate(ideal_grades, 1))
    return dcg / idcg if idcg > 0 else 0.0


def case_metrics(case: QueryCase, item_ids: Sequence[str], total: int) -> dict[str, Any]:
    """单条查询指标：must_hit=2 级、should_hit=1 级；负例看 zero_hit 与 must_not。"""
    top10 = list(item_ids[:10])
    relevant: dict[str, int] = {}
    for asset_id in case.should_hit:
        relevant[asset_id] = 1
    for asset_id in case.must_hit:
        relevant[asset_id] = 2
    must_not_hits = [asset_id for asset_id in top10 if asset_id in set(case.must_not)]
    if case.difficulty == "negative":
        zero_hit_ok = (total == 0 and not item_ids) if case.zero_hit else True
        passed = zero_hit_ok and not must_not_hits
        return {
            "hit_rate_at_5": None,
            "recall_at_10": None,
            "mrr_at_10": None,
            "ndcg_at_10": None,
            "zero_hit_ok": zero_hit_ok,
            "must_not_violations": must_not_hits,
            "passed": passed,
        }
    hit_targets = set(case.must_hit) if case.must_hit else set(relevant)
    hit_at_5 = float(any(asset_id in hit_targets for asset_id in top10[:5]))
    recall = len([asset_id for asset_id in top10 if asset_id in relevant]) / len(relevant) if relevant else 0.0
    first_rank = next((index for index, asset_id in enumerate(top10, 1) if asset_id in relevant), None)
    mrr = 1.0 / first_rank if first_rank is not None else 0.0
    ndcg = _ndcg_at_10(relevant, top10)
    passed = recall >= 1.0 - 1e-9 and not must_not_hits
    return {
        "hit_rate_at_5": round(hit_at_5, 6),
        "recall_at_10": round(recall, 6),
        "mrr_at_10": round(mrr, 6),
        "ndcg_at_10": round(ndcg, 6),
        "zero_hit_ok": None,
        "must_not_violations": must_not_hits,
        "passed": passed,
    }


def p95(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[index]


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def aggregate_results(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """对一组单条查询结果聚合指标；正负例分开统计，不把负例通过率混入平均召回。"""
    positive = [item for item in results if case_field(item, "difficulty") != "negative"]
    negative = [item for item in results if case_field(item, "difficulty") == "negative"]
    latencies = [float(item["elapsed_ms"]) for item in results]
    data: dict[str, Any] = {"n": len(results), "p95_ms": round(p95(latencies), 2)}
    if positive:
        data.update(
            {
                "positive_n": len(positive),
                "hit_rate_at_5": round(_mean([float(item["metrics"]["hit_rate_at_5"]) for item in positive]), 4),
                "recall_at_10": round(_mean([float(item["metrics"]["recall_at_10"]) for item in positive]), 4),
                "mrr_at_10": round(_mean([float(item["metrics"]["mrr_at_10"]) for item in positive]), 4),
                "ndcg_at_10": round(_mean([float(item["metrics"]["ndcg_at_10"]) for item in positive]), 4),
                "must_not_violations": sum(len(item["metrics"]["must_not_violations"]) for item in positive),
            }
        )
    else:
        data["positive_n"] = 0
        for metric in POSITIVE_METRICS:
            data[metric] = None
    if negative:
        data.update(
            {
                "negative_n": len(negative),
                "negative_pass_rate": round(_mean([1.0 if item["metrics"]["passed"] else 0.0 for item in negative]), 4),
                "negative_false_positives": sum(0 if item["metrics"]["passed"] else 1 for item in negative),
            }
        )
    else:
        data["negative_n"] = 0
        data["negative_pass_rate"] = None
        data["negative_false_positives"] = 0
    return data


def group_results(results: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {
        "overall": aggregate_results(results),
        "positive": aggregate_results([item for item in results if case_field(item, "difficulty") != "negative"]),
        "negative": aggregate_results([item for item in results if case_field(item, "difficulty") == "negative"]),
    }
    for difficulty in ("easy", "medium", "hard", "negative"):
        subset = [item for item in results if case_field(item, "difficulty") == difficulty]
        if subset:
            groups[f"difficulty:{difficulty}"] = aggregate_results(subset)
    media_values = sorted(
        {case_field(item, "media") for item in results if case_field(item, "difficulty") != "negative"}
    )
    for media in media_values:
        subset = [
            item
            for item in results
            if case_field(item, "difficulty") != "negative" and case_field(item, "media") == media
        ]
        groups[f"media:{media}"] = aggregate_results(subset)
    return groups


def compare_groups(
    current_groups: Mapping[str, Mapping[str, Any]],
    baseline_groups: Mapping[str, Mapping[str, Any]],
    *,
    threshold: float = DEFAULT_REGRESSION_THRESHOLD,
) -> dict[str, Any]:
    """按分组比较基线；用例数不足 5 的组只展示差值，不做回归判定。"""
    deltas: list[dict[str, Any]] = []
    regressions: list[dict[str, Any]] = []
    for group, current in current_groups.items():
        baseline = baseline_groups.get(group)
        if not baseline:
            continue
        is_negative = bool(group == "negative" or group.startswith("difficulty:negative"))
        metrics = ("negative_pass_rate",) if is_negative else POSITIVE_METRICS
        for metric in metrics:
            cur = current.get(metric)
            base = baseline.get(metric)
            if not isinstance(cur, (int, float)) or not isinstance(base, (int, float)):
                continue
            delta = round(float(cur) - float(base), 4)
            item = {
                "group": group,
                "metric": metric,
                "baseline": round(float(base), 4),
                "current": round(float(cur), 4),
                "delta": delta,
            }
            deltas.append(item)
            enough = min(int(current.get("n", 0)), int(baseline.get("n", 0))) >= REGRESSION_GROUP_MIN_CASES
            if enough and delta < -threshold - 1e-9:
                regressions.append({**item, "threshold": -threshold})
    return {"deltas": deltas, "regressions": regressions, "threshold": threshold}


def _check_value(item: Mapping[str, Any], key: str, expected: Any, violations: list[dict[str, Any]]) -> None:
    actual = item.get(key)
    if actual != expected:
        violations.append(
            {
                "rule": f"filter_{key}",
                "asset_id": item.get("asset_id"),
                "message": f"{key}={actual!r}，期望 {expected!r}",
            }
        )


def _check_duration(item: Mapping[str, Any], filters: Mapping[str, Any], violations: list[dict[str, Any]]) -> None:
    low, high = filters.get("duration_min"), filters.get("duration_max")
    if low is None and high is None:
        return
    technical = item.get("technical") if isinstance(item.get("technical"), Mapping) else {}
    duration = technical.get("duration")
    if not isinstance(duration, (int, float)) or isinstance(duration, bool):
        violations.append({"rule": "duration_missing", "asset_id": item.get("asset_id"), "message": "缺少时长"})
        return
    if low is not None and duration < float(low):
        violations.append(
            {"rule": "duration_min", "asset_id": item.get("asset_id"), "message": f"时长 {duration} < {low}"}
        )
    if high is not None and duration > float(high):
        violations.append(
            {"rule": "duration_max", "asset_id": item.get("asset_id"), "message": f"时长 {duration} > {high}"}
        )


def _item_filter_violations(item: Mapping[str, Any], filters: Mapping[str, Any]) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    _check_value(item, "status", filters.get("status", "active"), violations)
    for key in ("media_type", "category"):
        if filters.get(key) is not None:
            _check_value(item, key, filters[key], violations)
    item_tags = {str(tag).casefold() for tag in item.get("tags", [])}
    required = {str(tag).casefold() for tag in filters.get("tags", [])}
    excluded = {str(tag).casefold() for tag in filters.get("exclude_tags", [])}
    missing = sorted(required - item_tags)
    if missing:
        violations.append({"rule": "tags_missing", "asset_id": item.get("asset_id"), "message": f"缺少标签 {missing}"})
    forbidden = sorted(excluded & item_tags)
    if forbidden:
        violations.append(
            {"rule": "exclude_tags", "asset_id": item.get("asset_id"), "message": f"含排除标签 {forbidden}"}
        )
    _check_duration(item, filters, violations)
    return violations


def _page_violations(
    case: FilterCase, items: Sequence[Mapping[str, Any]], total: int, ids: list[str]
) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    if len(set(ids)) != len(ids):
        violations.append({"rule": "duplicate_items", "asset_id": None, "message": "同页出现重复资产"})
    limit = int(case.filters.get("limit", 20))
    offset = int(case.filters.get("offset", 0))
    if len(items) > limit:
        violations.append({"rule": "limit", "asset_id": None, "message": f"返回 {len(items)} 条超过 limit={limit}"})
    if total < offset + len(items):
        violations.append({"rule": "pagination_total", "asset_id": None, "message": "total 小于 offset + 本页条数"})
    if offset == 0 and total <= limit and len(items) != total:
        violations.append({"rule": "pagination_count", "asset_id": None, "message": "total 与首页条数不一致"})
    min_items = case.expect.get("min_items")
    if isinstance(min_items, int) and total < min_items:
        violations.append({"rule": "min_items", "asset_id": None, "message": f"total={total} < min_items={min_items}"})
    expected_total = case.expect.get("expected_total")
    if isinstance(expected_total, int) and total != expected_total:
        violations.append({"rule": "expected_total", "asset_id": None, "message": f"total={total} != {expected_total}"})
    if isinstance(case.expect.get("forbid_ids"), list):
        forbidden = {str(item) for item in case.expect["forbid_ids"]}
        found = sorted(forbidden & set(ids))
        if found:
            violations.append({"rule": "forbid_ids", "asset_id": None, "message": f"命中禁止资产 {found}"})
    return violations


def filter_case_violations(
    case: FilterCase,
    items: Sequence[Mapping[str, Any]],
    total: int,
    meta: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """检查硬过滤零泄漏、分页一致性与最小样量。"""
    del meta
    violations: list[dict[str, Any]] = []
    if "media_type" in case.expect:
        for item in items:
            if item.get("media_type") != case.expect["media_type"]:
                violations.append(
                    {"rule": "expect_media", "asset_id": item.get("asset_id"), "message": "不符合期望媒体类型"}
                )
    for item in items:
        violations.extend(_item_filter_violations(item, case.filters))
    ids = [str(item.get("asset_id")) for item in items]
    violations.extend(_page_violations(case, items, total, ids))
    return violations
