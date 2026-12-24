"""基于评测报告诊断明细离线校准门槛/权重/视觉增益，并支持失败查询回流。

不访问数据库、不重新编码向量：输入为 `scripts/eval_retrieval.py --report-dir` 产出的 JSON 报告。
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cubby_library.retrieval import constants as retr_constants  # noqa: E402
from cubby_library.retrieval.constants import (  # noqa: E402
    AUDIO_TEXT_RELEVANCE_FLOORS,
    DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR,
    DEFAULT_TEXT_RELEVANCE_FLOOR,
    DEFAULT_VISUAL_RELEVANCE_FLOOR,
    LEXICAL_COVERAGE_FLOOR,
    RERANK_WEIGHTS,
    SEMANTIC_RELATIVE_CUTOFF,
)
from cubby_library.retrieval.features import semantic_similarity  # noqa: E402
from scripts.eval_kit.dataset import QueryCase, read_json, write_json, write_jsonl  # noqa: E402
from scripts.eval_kit.gates import confirmed_gate_failures  # noqa: E402
from scripts.eval_kit.metrics import case_metrics, group_results  # noqa: E402

FEATURE_NAMES = ("tag_coverage", "semantic_sim", "bm25_norm", "field_exact", "quality", "freshness", "usage")


@dataclass(frozen=True)
class Combo:
    text_floor: float
    visual_floor: float
    lexical_floor: float
    visual_gain: float
    weights: dict[str, float]
    name: str
    audio_text_floor: float | None = None

    def label(self) -> str:
        return (
            f"{self.name}:text{self.text_floor:.3f}/vis{self.visual_floor:.3f}/"
            f"lex{self.lexical_floor:.2f}/gain{self.visual_gain:.2f}"
        )


def _mode_float(value: Any, default: float) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _report_model_name(report: dict[str, Any], slot: str, floors: Any) -> str:
    models = report.get("models") or {}
    slot_info = models.get(slot) if isinstance(models, dict) else None
    if isinstance(slot_info, dict) and isinstance(slot_info.get("name"), str) and slot_info["name"]:
        return str(slot_info["name"])
    if isinstance(floors, dict) and len(floors) == 1:
        return str(next(iter(floors)))
    return ""


def _current_settings(report: dict[str, Any]) -> dict[str, Any]:
    snapshot = report.get("config_snapshot") or {}
    text_floors = snapshot.get("text_relevance_floors")
    audio_floors = snapshot.get("audio_text_relevance_floors")
    visual_floors = snapshot.get("visual_relevance_floors")
    gains = snapshot.get("visual_semantic_gains") or {}
    text_model = _report_model_name(report, "text", text_floors)
    image_model = _report_model_name(report, "image", visual_floors)
    weights = snapshot.get("rerank_weights") or dict(RERANK_WEIGHTS)
    text_floor = (
        text_floors.get(text_model)
        if isinstance(text_floors, dict) and text_model in text_floors
        else snapshot.get("default_text_relevance_floor")
    )
    audio_text_floor = (
        audio_floors.get(text_model)
        if isinstance(audio_floors, dict) and text_model in audio_floors
        else snapshot.get("default_audio_text_relevance_floor")
    )
    if not isinstance(audio_floors, dict) or not audio_floors:
        audio_text_floor = (
            AUDIO_TEXT_RELEVANCE_FLOORS.get(text_model, DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR)
            if text_model
            else DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR
        )
    visual_floor = (
        visual_floors.get(image_model)
        if isinstance(visual_floors, dict) and image_model in visual_floors
        else snapshot.get("default_visual_relevance_floor")
    )
    if isinstance(gains, dict) and image_model in gains:
        current_gain = gains[image_model]
    else:
        current_gain = next(iter(gains.values())) if isinstance(gains, dict) and gains else 1.0
    return {
        "text_floor": _mode_float(text_floor, DEFAULT_TEXT_RELEVANCE_FLOOR),
        "audio_text_floor": _mode_float(audio_text_floor, DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR),
        "visual_floor": _mode_float(visual_floor, DEFAULT_VISUAL_RELEVANCE_FLOOR),
        "lexical_floor": _mode_float(snapshot.get("lexical_coverage_floor"), LEXICAL_COVERAGE_FLOOR),
        "visual_gain": float(current_gain),
        "weights": {str(key): float(value) for key, value in weights.items()},
    }


def _parse_floats(raw: str | None, defaults: list[float]) -> list[float]:
    if not raw:
        return defaults
    values = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            values.append(round(float(part), 4))
    return sorted(set(values)) or defaults


def _weight_presets(raw_path: str | None, current: dict[str, float]) -> list[tuple[str, dict[str, float]]]:
    if not raw_path:
        return [("current", current)]
    path = Path(raw_path).expanduser()
    data = read_json(path)
    if not isinstance(data, list) or not data:
        raise ValueError("权重网格文件必须是非空 JSON 数组，每项含 name 与 weights")
    presets: list[tuple[str, dict[str, float]]] = [("current", current)]
    for index, item in enumerate(data):
        if not isinstance(item, dict) or not isinstance(item.get("weights"), dict):
            raise ValueError(f"权重网格第 {index + 1} 项缺少 weights 对象")
        weights = {**current, **{str(k): float(v) for k, v in item["weights"].items()}}
        total = sum(weights.values())
        if total <= 0:
            raise ValueError(f"权重网格 {item.get('name', index)} 权重和必须为正")
        presets.append((str(item.get("name") or f"w{index + 1}"), weights))
    return presets


def _build_combos(args: argparse.Namespace, current: dict[str, Any]) -> list[Combo]:
    text_floors = _parse_floats(
        args.text_floors,
        sorted({round(max(0.0, current["text_floor"] + d), 3) for d in (-0.04, -0.02, 0.0, 0.02, 0.04, 0.06)}),
    )
    visual_floors = _parse_floats(
        args.visual_floors,
        sorted({round(max(0.0, current["visual_floor"] + d), 3) for d in (-0.04, 0.0, 0.04)}),
    )
    lexical_floors = _parse_floats(
        args.lexical_floors,
        sorted({round(min(1.0, max(0.0, current["lexical_floor"] + d)), 3) for d in (-0.1, 0.0, 0.1)}),
    )
    gains = _parse_floats(
        args.visual_gains, sorted({1.0, current["visual_gain"], round(current["visual_gain"] + 0.2, 2)})
    )
    presets = _weight_presets(args.weight_grid, current["weights"])
    audio_offset = current["audio_text_floor"] - current["text_floor"]
    combos: list[Combo] = []
    for text_floor, visual_floor, lexical_floor, gain, (name, weights) in itertools.product(
        text_floors, visual_floors, lexical_floors, gains, presets
    ):
        combos.append(
            Combo(
                text_floor=text_floor,
                visual_floor=visual_floor,
                lexical_floor=lexical_floor,
                visual_gain=gain,
                weights={key: float(weights.get(key, 0.0)) for key in FEATURE_NAMES},
                name=name,
                audio_text_floor=round(max(0.0, text_floor + audio_offset), 3),
            )
        )
    return combos


def _lexically_admitted(gate: dict[str, Any], lexical: float) -> bool:
    return (
        float(gate.get("field_exact") or 0.0) >= lexical
        or bool(gate.get("tag_route_hit") and float(gate.get("tag_coverage") or 0.0) >= lexical)
        or bool(gate.get("fulltext_route_hit") and float(gate.get("fulltext_coverage") or 0.0) >= lexical)
    )


def _admitted_with(gate: dict[str, Any] | None, combo: Combo, *, media_type: str = "") -> bool:
    if not gate:
        return False
    if _lexically_admitted(gate, combo.lexical_floor):
        return True
    text_floor = (
        combo.audio_text_floor if media_type == "audio" and combo.audio_text_floor is not None else combo.text_floor
    )
    text_sim = gate.get("text_sim")
    if isinstance(text_sim, (int, float)) and float(text_sim) >= text_floor:
        return True
    visual_sim = gate.get("visual_sim")
    return isinstance(visual_sim, (int, float)) and float(visual_sim) >= combo.visual_floor


def _score_candidate(candidate: dict[str, Any], combo: Combo) -> float:
    features = candidate.get("features")
    if not isinstance(features, dict):
        raise ValueError(f"候选 {candidate.get('asset_id')} 缺少重排特征，请用更新后的 eval_retrieval.py 重跑报告")
    values = features.get("values") or {}
    lines = features.get("lines") or {}
    semantic = semantic_similarity(values.get("text_sim"), values.get("visual_sim"), combo.visual_gain)
    weighted = 0.0
    total_weight = 0.0
    for name in FEATURE_NAMES:
        weight = combo.weights.get(name, 0.0)
        value = semantic if name == "semantic_sim" else values.get(name)
        if value is None:
            status = (lines.get(name) or {}).get("status")
            if status == "temporary_missing":
                continue
            value = 0.0
        weighted += weight * float(value)
        total_weight += weight
    if total_weight <= 0.0:
        return 0.0
    return max(0.0, min(1.0, weighted / total_weight))


def _query_case(case: dict[str, Any]) -> QueryCase:
    expected = case.get("expected") or {}
    return QueryCase(
        case_id=str(case["case_id"]),
        query=str(case["query"]),
        difficulty=str(case["difficulty"]),
        media=str(case["media"]),
        source=str(case.get("source", "manual")),
        review_status=str(case.get("review_status", "draft")),
        filters=dict(case.get("filters") or {}),
        must_hit=tuple(expected.get("must_hit") or []),
        should_hit=tuple(expected.get("should_hit") or []),
        must_not=tuple(expected.get("must_not") or []),
        zero_hit=bool(expected.get("zero_hit", False)),
    )


def _simulate_item(entry: dict[str, Any], combo: Combo) -> dict[str, Any]:
    case_dict = entry["case"]
    diagnostics = entry.get("diagnostics") or {}
    admitted: list[tuple[float, dict[str, Any], float | None]] = []
    for candidate in (diagnostics.get("candidates") or {}).values():
        gate = candidate.get("gate")
        media_type = str(candidate.get("media_type") or "")
        if not isinstance(gate, dict) or not _admitted_with(gate, combo, media_type=media_type):
            continue
        features = candidate.get("features") or {}
        values = features.get("values") or {}
        semantic = semantic_similarity(values.get("text_sim"), values.get("visual_sim"), combo.visual_gain)
        admitted.append((_score_candidate(candidate, combo), candidate, semantic))
    top_semantic = max((semantic for _score, _candidate, semantic in admitted if semantic is not None), default=None)
    scored: list[tuple[float, dict[str, Any]]] = []
    for score, candidate, semantic in admitted:
        gate = candidate.get("gate") or {}
        if (
            not _lexically_admitted(gate, combo.lexical_floor)
            and semantic is not None
            and top_semantic
            and semantic < top_semantic * SEMANTIC_RELATIVE_CUTOFF
        ):
            continue
        scored.append((score, candidate))
    ordered = sorted(scored, key=lambda pair: str(pair[1].get("asset_id", "")))
    ordered.sort(key=lambda pair: str(pair[1].get("created_at", "")), reverse=True)
    ordered.sort(key=lambda pair: pair[0], reverse=True)
    ranked_ids = [str(candidate.get("asset_id")) for _score, candidate in ordered]
    metrics = case_metrics(_query_case(case_dict), ranked_ids[:10], len(ranked_ids))
    return {
        "case": case_dict,
        "result": {
            "total": len(ranked_ids),
            "top": [{"asset_id": aid} for aid in ranked_ids[:10]],
        },
        "metrics": metrics,
        "elapsed_ms": float(entry.get("elapsed_ms", 0.0)),
    }


def _evaluate_combo(results: list[dict[str, Any]], combo: Combo) -> dict[str, Any]:
    simulated = [_simulate_item(entry, combo) for entry in results]
    groups = group_results(simulated)
    gate_failures, _confirmed = confirmed_gate_failures(simulated)
    must_not_violations = [
        item["case"]["case_id"]
        for item in simulated
        if item["case"].get("review_status") == "confirmed" and (item["metrics"].get("must_not_violations") or [])
    ]
    if must_not_violations:
        gate_failures = [*gate_failures, f"must_not 违规：{', '.join(must_not_violations)}"]
    failed_cases = [
        item["case"]["case_id"]
        for item in simulated
        if not item["metrics"].get("passed", False) or item["metrics"].get("hit_rate_at_5") == 0.0
    ]
    overall = groups.get("overall", {})
    positive = groups.get("positive", {})
    negative = groups.get("negative", {})
    return {
        "combo": {
            "name": combo.name,
            "text_floor": combo.text_floor,
            "visual_floor": combo.visual_floor,
            "lexical_floor": combo.lexical_floor,
            "visual_gain": combo.visual_gain,
            "weights": combo.weights,
        },
        "label": combo.label(),
        "gate_pass": not gate_failures,
        "gate_failures": gate_failures,
        "overall": overall,
        "positive": positive,
        "negative": negative,
        "failed_cases": failed_cases,
        "rank_score": [
            1 if not gate_failures else 0,
            _mode_float(negative.get("negative_pass_rate"), 0.0),
            _mode_float(positive.get("ndcg_at_10"), 0.0),
            _mode_float(positive.get("mrr_at_10"), 0.0),
            _mode_float(positive.get("recall_at_10"), 0.0),
            _mode_float(positive.get("hit_rate_at_5"), 0.0),
        ],
    }


def _sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(row["rank_score"])


def _cluster_key(case: dict[str, Any]) -> str:
    expected = case.get("expected") or {}
    must_hit = expected.get("must_hit") or []
    if isinstance(must_hit, list) and must_hit:
        return str(must_hit[0])
    return str(case.get("case_id", ""))


def _split_results(
    results: list[dict[str, Any]], train_ratio: float, *, min_split_total: int = 20
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """按目标素材簇键 SHA-256 确定性切分 train/validation，防止同一素材的改写查询跨折泄漏。"""
    if not 0 < train_ratio <= 1.0:
        raise ValueError("--train-ratio 必须在 (0, 1] 区间内")
    if train_ratio >= 1.0:
        return results, [], "train_ratio=1.0：未切分，全部样本参与扫参（存在样本内过拟合风险）"
    if len(results) < min_split_total:
        return (
            results,
            [],
            f"结果数 {len(results)} < {min_split_total}，自动不切分（小样本仅作观察，存在过拟合风险）",
        )
    threshold = train_ratio * 1000.0
    train: list[dict[str, Any]] = []
    validation: list[dict[str, Any]] = []
    for entry in results:
        case = entry.get("case") or {}
        digest = hashlib.sha256(_cluster_key(case).encode("utf-8")).hexdigest()
        bucket = int(digest[:8], 16) % 1000
        (train if bucket < threshold else validation).append(entry)
    if not train or not validation:
        if _move_one_cluster_to_missing(train, validation):
            return train, validation, f"按素材簇切分后某折为空，已整簇迁移保证验证集非空（train_ratio={train_ratio}）"
        return results, [], "全部用例属于同一目标素材簇无法按簇切分，已回退为不切分（存在过拟合风险）"
    return train, validation, f"按素材簇 SHA-256 确定性切分（train_ratio={train_ratio}）"


def _move_one_cluster_to_missing(train: list[dict[str, Any]], validation: list[dict[str, Any]]) -> bool:
    source, target = (train, validation) if train and not validation else (validation, train)
    if not target and len({_cluster_key(e.get("case") or {}) for e in source}) < 2:
        return False
    if not source:
        return False
    clusters: dict[str, list[dict[str, Any]]] = {}
    for entry in source:
        clusters.setdefault(_cluster_key(entry.get("case") or {}), []).append(entry)
    if len(clusters) < 2:
        return False
    move_key = sorted(clusters, key=lambda key: hashlib.sha256(key.encode("utf-8")).hexdigest())[-1]
    target.extend(clusters.pop(move_key))
    source[:] = [entry for cluster_entries in clusters.values() for entry in cluster_entries]
    return True


def _evaluate_grid(
    train_set: list[dict[str, Any]],
    val_set: list[dict[str, Any]],
    combos: list[Combo],
    top_n: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    paired = [(combo, _evaluate_combo(train_set, combo)) for combo in combos]
    paired.sort(key=lambda pair: _sort_key(pair[1]), reverse=True)
    chosen = paired[: max(1, top_n)]
    train_rows = [row for _combo, row in chosen]
    val_rows = [_evaluate_combo(val_set, combo) for combo, _row in chosen] if val_set else []
    return train_rows, val_rows, [row for _combo, row in paired]


def _export_failure_cases(report: dict[str, Any], out_path: Path) -> int:
    mode = str(report.get("mode", ""))
    resolved = out_path.expanduser().resolve()
    if mode == "real" and (resolved == ROOT or resolved.is_relative_to(ROOT)):
        raise ValueError("真实库失败查询不得导出到仓库目录")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in report.get("failures") or []:
        case = item.get("case") or {}
        if not case.get("case_id") or not case.get("query") or case["case_id"] in seen:
            continue
        seen.add(case["case_id"])
        rows.append(
            {
                "case_id": f"{case['case_id']}_reflow",
                "query": case["query"],
                "difficulty": case.get("difficulty", "medium"),
                "media": case.get("media", "mixed"),
                "source": "failure",
                "review_status": "draft",
                "filters": case.get("filters") or {},
                "expected": case.get("expected") or {},
            }
        )
    write_jsonl(resolved, rows)
    return len(rows)


def _ltr_calibration_note(report: dict[str, Any], default_ranker_mode: str | None = None) -> str:
    """规则阈值/权重网格校准仅在规则栈下对应线上行为；LTR 报告或 LTR 默认模式下给出提示。"""
    mode = retr_constants.DEFAULT_RANKER_MODE if default_ranker_mode is None else default_ranker_mode
    results = report.get("results") or []
    report_ltr = any(
        isinstance(entry, dict)
        and isinstance(entry.get("diagnostics"), dict)
        and entry["diagnostics"].get("ranker") == "ltr"
        for entry in results[:10]
    )
    if not report_ltr and mode != "ltr":
        return ""
    return (
        f"规则参数校准仅在规则栈模式下对应线上行为（检测到报告 LTR={report_ltr}，"
        f"当前 DEFAULT_RANKER_MODE={mode!r}）。以下校准结果仅是按规则门槛栈反事实离线模拟，"
        "不代表线上 LTR 排序与准入效果；校准 LTR 请评估 tau 与模型权重，而非 text/visual 硬门槛。"
    )


def _emit_ltr_calibration_note(report: dict[str, Any]) -> str:
    note = _ltr_calibration_note(report)
    if note:
        print(f"提示：{note}", file=sys.stderr)
    return note


def _attach_ltr_note(payload: dict[str, Any], note: str) -> None:
    if note:
        payload["ltr_mode_note"] = note


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="基于评测诊断报告离线校准门槛/权重/视觉增益，支持失败查询回流")
    parser.add_argument("--report", required=True, help="eval_retrieval.py 输出的 JSON 报告路径")
    parser.add_argument("--text-floors", default=None, help="逗号分隔的文本语义门槛网格（默认围绕当前值）")
    parser.add_argument("--visual-floors", default=None, help="逗号分隔的视觉语义门槛网格")
    parser.add_argument("--lexical-floors", default=None, help="逗号分隔的词法覆盖率门槛网格")
    parser.add_argument("--visual-gains", default=None, help="逗号分隔的视觉语义校准增益网格")
    parser.add_argument("--weight-grid", default=None, help="权重网格 JSON（[{name, weights:{...}}]）")
    parser.add_argument(
        "--train-ratio",
        type=float,
        default=0.7,
        help="按目标素材簇确定性切分训练集比例（默认 0.7，仅 ≥20 条结果时切分；1.0 表示不切分）",
    )
    parser.add_argument("--top", type=int, default=10, help="输出前 N 个配置（默认 10）")
    parser.add_argument("--out", default=None, help="完整校准结果 JSON 输出路径")
    parser.add_argument("--export-failures", default=None, help="把报告中的失败查询导出为 draft JSONL")
    parser.add_argument("--export-only", action="store_true", help="只导出失败查询，不跑校准网格")
    args = parser.parse_args(argv)
    report_path = Path(args.report).expanduser()
    if not report_path.is_file():
        raise SystemExit(f"错误：报告不存在：{report_path}")
    try:
        report = read_json(report_path)
        if not isinstance(report, dict):
            raise ValueError("报告格式不正确")
        exported = _export_failure_cases(report, Path(args.export_failures)) if args.export_failures else 0
        if args.export_only:
            print(f"已导出失败查询 {exported} 条到 {args.export_failures}")
            return 0
        current = _current_settings(report)
        combos = _build_combos(args, current)
        results = report.get("results") or []
        if not results:
            print("错误：报告中没有逐条评测结果（自检失败的报告无法校准）", file=sys.stderr)
            return 2
        ltr_note = _emit_ltr_calibration_note(report)
        train_set, val_set, split_note = _split_results(results, float(args.train_ratio))
        train_rows, val_rows, evaluated = _evaluate_grid(train_set, val_set, combos, max(1, args.top))
        split_info = {
            "train_ratio": float(args.train_ratio),
            "split_applied": bool(val_set),
            "note": split_note,
            "train_n": len(train_set),
            "validation_n": len(val_set),
        }
        if args.out:
            out_path = Path(args.out).expanduser()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_payload: dict[str, Any] = {
                "source_report": report_path.name,
                "mode": report.get("mode"),
                "current": current,
                "split": split_info,
                "combos_tested": len(evaluated),
                "top": train_rows,
                "train": train_rows,
                "validation": val_rows,
            }
            _attach_ltr_note(out_payload, ltr_note)
            write_json(out_path, out_payload)
        print(f"{split_note}（train={len(train_set)}，validation={len(val_set)}）")
        print(f"共评估 {len(evaluated)} 组配置；训练集指标最好的前 {min(args.top, len(train_rows))} 组：")
        for index, row in enumerate(train_rows, 1):
            positive = row["positive"]
            negative = row["negative"]
            gate_text = "通过" if row["gate_pass"] else f"未通过({len(row['gate_failures'])})"
            print(
                f"{index:>2}. {row['label']} | 门禁:{gate_text} | HR@5={positive.get('hit_rate_at_5')} "
                f"R@10={positive.get('recall_at_10')} MRR={positive.get('mrr_at_10')} "
                f"nDCG={positive.get('ndcg_at_10')} 负例通过={negative.get('negative_pass_rate')} "
                f"| 失败:{len(row['failed_cases'])}"
            )
            for failure in row["gate_failures"]:
                print(f"      门禁：{failure}")
        for index, (v_row,) in enumerate(zip(val_rows, strict=True), 1):
            vp = v_row["positive"]
            vn = v_row["negative"]
            print(
                f"  [独立验证 #{index}] {v_row['label']} | 门禁:{'通过' if v_row['gate_pass'] else '未通过'}"
                f" | HR@5={vp.get('hit_rate_at_5')} R@10={vp.get('recall_at_10')} nDCG={vp.get('ndcg_at_10')}"
                f" 负例通过={vn.get('negative_pass_rate')}"
            )
        if args.export_failures:
            print(f"已导出失败查询 {exported} 条到 {args.export_failures}")
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
