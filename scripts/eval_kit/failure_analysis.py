"""失败归因与 top10 快照比较（阶段 3/4 的诊断消费端）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from cubby_library.retrieval.constants import SEMANTIC_RELATIVE_CUTOFF
from scripts.eval_kit.dataset import QueryCase

_FILTER_KEYS = ("media_type", "category", "tags", "exclude_tags", "status", "duration_min", "duration_max")


def _filter_mismatch(meta: Mapping[str, Any], filters: Mapping[str, Any]) -> str | None:
    for key in ("media_type", "category"):
        expected = filters.get(key)
        if expected is not None and meta.get(key) != expected:
            return f"目标 {key}={meta.get(key)!r}，显式过滤要求 {expected!r}"
    status = filters.get("status", "active")
    if meta.get("status") != status:
        return f"目标状态为 {meta.get('status')!r}，过滤要求 {status!r}"
    tags = {str(tag).casefold() for tag in meta.get("tags", [])}
    required = {str(tag).casefold() for tag in filters.get("tags", [])}
    if not required.issubset(tags):
        return f"目标缺少必需标签 {sorted(required - tags)}"
    excluded = {str(tag).casefold() for tag in filters.get("exclude_tags", [])}
    if tags & excluded:
        return f"目标命中排除标签 {sorted(tags & excluded)}"
    technical = meta.get("technical") if isinstance(meta.get("technical"), Mapping) else {}
    duration = technical.get("duration")
    low, high = filters.get("duration_min"), filters.get("duration_max")
    if low is not None and (not isinstance(duration, (int, float)) or duration < float(low)):
        return f"目标时长 {duration!r} 不满足 duration_min={low}"
    if high is not None and (not isinstance(duration, (int, float)) or duration > float(high)):
        return f"目标时长 {duration!r} 不满足 duration_max={high}"
    return None


def _gate_detail(gate: Mapping[str, Any]) -> str:
    return (
        "准入门槛未通过："
        f"field_exact={gate.get('field_exact')} tag_cov={gate.get('tag_coverage')} "
        f"fulltext_cov={gate.get('fulltext_coverage')} text_sim={gate.get('text_sim')}/{gate.get('text_floor')} "
        f"visual_sim={gate.get('visual_sim')}/{gate.get('visual_floor')} lexical_floor={gate.get('lexical_floor')}"
    )


def _feature_detail(features: Mapping[str, Any]) -> str:
    lines = features.get("lines") if isinstance(features.get("lines"), Mapping) else {}
    ranked = sorted(
        lines.items(),
        key=lambda item: -float(item[1].get("contribution", 0.0)) if isinstance(item[1], Mapping) else 0.0,
    )
    parts = [
        f"{name}={line.get('contribution')}({line.get('value')}×{line.get('weight')})"
        for name, line in ranked[:4]
        if isinstance(line, Mapping) and float(line.get("contribution", 0.0)) > 0
    ]
    return f"score={features.get('score')}；主要贡献：{'、'.join(parts) or '无'}"


def _missing_target(case: QueryCase, top10: Sequence[str]) -> str | None:
    present = set(top10)
    for asset_id in (*case.must_hit, *case.should_hit):
        if asset_id not in present:
            return asset_id
    return None


def _positive_attribution(
    case: QueryCase,
    item: Mapping[str, Any],
    *,
    meta_by_id: Mapping[str, Mapping[str, Any]],
    filters: Mapping[str, Any],
) -> tuple[str, str] | None:
    result = item["result"]
    top10 = [str(entry["asset_id"]) for entry in result["top"][:10]]
    metrics = item["metrics"]
    target_id = _missing_target(case, top10)
    if target_id is None:
        if metrics.get("hit_rate_at_5") == 0.0:
            return ("ranked_outside_top5", "相关素材都在 Top10 内，但未进入 Top5")
        return None
    meta = meta_by_id.get(target_id)
    if meta is None:
        return ("bad_label", f"目标素材 {target_id} 不在当前素材库")
    mismatch = _filter_mismatch(meta, filters)
    if mismatch:
        return ("excluded_by_filter", mismatch)
    if meta.get("status") != "active":
        return ("inactive_asset", f"目标状态为 {meta.get('status')}")
    diagnostics = item.get("diagnostics") or {}
    candidates = diagnostics.get("candidates") or {}
    candidate = candidates.get(target_id)
    if candidate is None:
        return ("not_in_candidate_pool", f"目标未进入四路融合候选池（候选 {diagnostics.get('candidate_count', 0)} 条）")
    if not candidate.get("admitted"):
        gate = candidate.get("gate") or {}
        if candidate.get("relative_cutoff_excluded"):
            return (
                "gate_rejected",
                f"相对语义截断：仅靠语义准入且语义相似度低于本次最高语义相似度的 {SEMANTIC_RELATIVE_CUTOFF:.0%}",
            )
        return ("gate_rejected", _gate_detail(gate))
    rank = candidate.get("final_rank")
    features = candidate.get("features") or {}
    if isinstance(rank, int) and rank > 10:
        return ("ranked_low", f"目标最终第 {rank} 名；{_feature_detail(features)}")
    return ("ranked_low", f"目标未进入 Top10（rank={rank}）")


def attribute_failure(
    case: QueryCase,
    item: Mapping[str, Any],
    *,
    meta_by_id: Mapping[str, Mapping[str, Any]],
    filters: Mapping[str, Any],
) -> tuple[str | None, str | None]:
    """返回 (归因类别, 可读定位说明)；通过用例返回 (None, None)。"""
    metrics = item["metrics"]
    top10 = [str(entry["asset_id"]) for entry in item["result"]["top"][:10]]
    if case.difficulty == "negative":
        if metrics["passed"]:
            return None, None
        if metrics.get("zero_hit_ok") is False:
            top = top10[0] if top10 else "-"
            return "negative_false_positive", f"负例仍有返回，Top1={top}，total={item['result']['total']}"
        return "must_not_violation", f"命中 must_not：{metrics.get('must_not_violations')}"
    if metrics.get("must_not_violations"):
        return "must_not_violation", f"命中 must_not：{metrics.get('must_not_violations')}"
    if metrics["passed"] and metrics.get("hit_rate_at_5") == 1.0:
        return None, None
    return _positive_attribution(case, item, meta_by_id=meta_by_id, filters=filters)


def summarize_failures(failures: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for item in failures:
        key = str(item.get("attribution") or "unknown")
        summary[key] = summary.get(key, 0) + 1
    return summary


def build_snapshot_map(results: Sequence[Mapping[str, Any]], id_to_ref: Mapping[str, str]) -> dict[str, list[str]]:
    snapshot: dict[str, list[str]] = {}
    for item in results:
        case_id = item["case"]["case_id"]
        snapshot[case_id] = [
            id_to_ref.get(entry["asset_id"], entry["asset_id"]) for entry in item["result"]["top"][:10]
        ]
    return snapshot


def compare_snapshot(
    saved_top10: Mapping[str, Sequence[str]], current_top10: Mapping[str, Sequence[str]]
) -> dict[str, Any]:
    changed: list[str] = []
    added: list[str] = []
    removed: list[str] = []
    details: dict[str, Any] = {}
    for case_id, current in current_top10.items():
        if case_id not in saved_top10:
            added.append(case_id)
            continue
        saved = list(saved_top10[case_id])
        cur = list(current)
        if saved != cur:
            changed.append(case_id)
            details[case_id] = {"saved": saved, "current": cur}
    for case_id in saved_top10:
        if case_id not in current_top10:
            removed.append(case_id)
    return {"changed": changed, "added": added, "removed": removed, "details": details}
