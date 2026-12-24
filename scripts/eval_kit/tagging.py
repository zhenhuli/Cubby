"""打标/描述质量评测：金标对照、别名/包含等价与描述检查（docs/05 §2）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from scripts.eval_kit.dataset import TaggingCase

INT_FIELDS = ("tags_required", "caption_required", "description_required", "transcript_required", "forbidden_terms")
DEFAULT_TAGGING_GATES: dict[str, float] = {
    "tag_recall": 0.95,
    "tag_precision": 0.80,
    "tag_f1": 0.90,
    "category_accuracy": 0.95,
    "attribute_recall": 0.85,
}


def _norm(value: Any) -> str:
    return str(value).strip().casefold()


def _tag_aliases(spec: Any) -> tuple[str, list[str]]:
    if isinstance(spec, Mapping):
        name = str(spec.get("name", "")).strip()
        aliases = [str(item) for item in spec.get("aliases", [])]
        return name, aliases
    return str(spec), []


def _tag_match(gold_tag: str, aliases: Sequence[str], actual_norm: str, actual_raw: str) -> bool:
    candidates = {_norm(gold_tag), *(_norm(alias) for alias in aliases)}
    if actual_norm in candidates:
        return True
    if len(actual_norm) >= 2 and any(
        len(cand) >= 2 and (cand in actual_norm or actual_norm in cand) for cand in candidates
    ):
        return True
    return _norm(actual_raw) in candidates


def _tags_from_gold(gold: Mapping[str, Any]) -> list[tuple[str, list[str]]]:
    return [_tag_aliases(item) for item in gold.get("tags", [])]


def _missing_terms(terms: Sequence[Any], text: str) -> list[str]:
    haystack = _norm(text)
    return [str(term) for term in terms if _norm(term) not in haystack]


def _evaluate_tags(case: TaggingCase, actual: Mapping[str, Any], actual_tags: list[Any]) -> dict[str, Any]:
    gold_specs = _tags_from_gold(case.gold)
    gold_names = [name for name, _aliases in gold_specs]
    aliases_by_tag = {name: aliases for name, aliases in gold_specs}
    actual_norm = [(str(tag), _norm(tag)) for tag in actual_tags if str(tag).strip()]
    matched_gold: list[str] = []
    matched_actual_indexes: set[int] = set()
    for gold_name in gold_names:
        aliases = aliases_by_tag.get(gold_name, [])
        for index, (raw, norm) in enumerate(actual_norm):
            if index in matched_actual_indexes:
                continue
            if _tag_match(gold_name, aliases, norm, raw):
                matched_gold.append(gold_name)
                matched_actual_indexes.add(index)
                break
    extra = [raw for index, (raw, _norm_value) in enumerate(actual_norm) if index not in matched_actual_indexes]
    forbidden_gold_tags = {_norm(tag) for tag in case.gold.get("forbidden_tags", [])}
    forbidden_tags = [raw for raw, norm in actual_norm if norm in forbidden_gold_tags]
    tp = len(matched_gold)
    fp = len(extra)
    fn = len(gold_names) - tp
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "required_total": len(gold_names),
        "matched_tags": matched_gold,
        "missing_tags": [name for name in gold_names if name not in matched_gold],
        "extra_tags": extra,
        "forbidden_tags": forbidden_tags,
        "tag_precision": round(precision, 4),
        "tag_recall": round(recall, 4),
        "tag_f1": round(f1, 4),
        "extra_tag_count": len(extra),
        "actual_tag_count": len(actual_norm),
    }


def _evaluate_category(case: TaggingCase, actual: Mapping[str, Any]) -> dict[str, Any]:
    expected = case.gold.get("category", "")
    actual_category = str(actual.get("category") or "")
    return {
        "category_expected": expected,
        "category_actual": actual_category,
        "category_ok": _norm(expected) == _norm(actual_category),
    }


def _evaluate_attributes(case: TaggingCase, actual: Mapping[str, Any]) -> dict[str, Any]:
    required = case.gold.get("attributes_required") or {}
    actual_attrs = actual.get("attributes") if isinstance(actual.get("attributes"), Mapping) else {}
    missing: list[str] = []
    for key, expected in required.items():
        raw_actual = actual_attrs.get(key)
        if raw_actual is None:
            missing.append(str(key))
            continue
        exp_norm, act_norm = _norm(expected), _norm(raw_actual)
        if exp_norm not in act_norm and act_norm not in exp_norm:
            missing.append(f"{key}(期望 {expected}，实际 {raw_actual})")
    total = len(required)
    return {
        "attribute_total": total,
        "attribute_matched": total - len(missing),
        "attribute_missing": missing,
        "attribute_recall": round((total - len(missing)) / total, 4) if total else 1.0,
    }


def _evaluate_text(case: TaggingCase, actual: Mapping[str, Any]) -> dict[str, Any]:
    caption = str(actual.get("caption") or "")
    description = str(actual.get("description") or "")
    transcript = str(actual.get("transcript") or "")
    missing_caption = _missing_terms(case.gold.get("caption_required") or [], caption)
    missing_description = _missing_terms(case.gold.get("description_required") or [], description)
    missing_transcript = _missing_terms(case.gold.get("transcript_required") or [], transcript)
    forbidden_terms = [str(item) for item in case.gold.get("forbidden_terms") or []]
    corpus = " ".join(
        [
            caption,
            description,
            transcript,
            " ".join(str(tag) for tag in actual.get("tags") or []),
            " ".join(str(word) for word in actual.get("extra_keywords") or []),
        ]
    )
    forbidden_hits = [term for term in forbidden_terms if _norm(term) in _norm(corpus)]
    return {
        "caption_ok": not missing_caption,
        "description_ok": not missing_description,
        "transcript_ok": not missing_transcript,
        "missing_caption_terms": missing_caption,
        "missing_description_terms": missing_description,
        "missing_transcript_terms": missing_transcript,
        "forbidden_violations": forbidden_hits,
    }


def evaluate_tagging_case(case: TaggingCase, actual: Mapping[str, Any]) -> dict[str, Any]:
    actual_tags = list(actual.get("tags") or [])
    tag_metrics = _evaluate_tags(case, actual, actual_tags)
    category = _evaluate_category(case, actual)
    attributes = _evaluate_attributes(case, actual)
    text = _evaluate_text(case, actual)
    passed = (
        tag_metrics["tag_recall"] >= 1.0
        and not tag_metrics["extra_tags"]
        and not tag_metrics["forbidden_tags"]
        and category["category_ok"]
        and not attributes["attribute_missing"]
        and text["caption_ok"]
        and text["description_ok"]
        and text["transcript_ok"]
        and not text["forbidden_violations"]
    )
    return {
        "case_id": case.case_id,
        "asset_ref": case.asset_ref or case.case_id,
        "media_type": case.media_type,
        "review_status": case.review_status,
        "source": case.source,
        "actual_found": True,
        **tag_metrics,
        **category,
        **attributes,
        **text,
        "passed": passed,
    }


def _missing_actual(case: TaggingCase) -> dict[str, Any]:
    return {
        "case_id": case.case_id,
        "asset_ref": case.asset_ref or case.case_id,
        "media_type": case.media_type,
        "review_status": case.review_status,
        "source": case.source,
        "actual_found": False,
        "required_total": len(case.gold.get("tags") or []),
        "matched_tags": [],
        "missing_tags": [],
        "extra_tags": [],
        "forbidden_tags": [],
        "tag_precision": 0.0,
        "tag_recall": 0.0,
        "tag_f1": 0.0,
        "extra_tag_count": 0,
        "actual_tag_count": 0,
        "category_expected": case.gold.get("category", ""),
        "category_actual": None,
        "category_ok": False,
        "attribute_total": len(case.gold.get("attributes_required") or {}),
        "attribute_matched": 0,
        "attribute_missing": [],
        "attribute_recall": 0.0,
        "caption_ok": False,
        "description_ok": False,
        "transcript_ok": False,
        "missing_caption_terms": [],
        "missing_description_terms": [],
        "missing_transcript_terms": [],
        "forbidden_violations": [],
        "passed": False,
    }


def _actual_index(actual_rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    index: dict[str, Mapping[str, Any]] = {}
    for row in actual_rows:
        for key in ("case_id", "asset_ref", "asset_id"):
            value = row.get(key)
            if isinstance(value, str) and value:
                index.setdefault(value, row)
    return index


def _aggregate_tagging(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"n": 0}
    actual_count = sum(int(row.get("actual_tag_count", 0)) for row in rows)
    extra_count = sum(int(row.get("extra_tag_count", 0)) for row in rows)
    return {
        "n": len(rows),
        "actual_found_rate": round(sum(1 for row in rows if row.get("actual_found")) / len(rows), 4),
        "tag_precision": round(sum(float(row["tag_precision"]) for row in rows) / len(rows), 4),
        "tag_recall": round(sum(float(row["tag_recall"]) for row in rows) / len(rows), 4),
        "tag_f1": round(sum(float(row["tag_f1"]) for row in rows) / len(rows), 4),
        "extra_rate": round(extra_count / actual_count, 4) if actual_count else 0.0,
        "required_missing": sum(
            len(row.get("missing_tags") or []) + len(row.get("forbidden_tags") or []) for row in rows
        ),
        "category_accuracy": round(sum(1 for row in rows if row.get("category_ok")) / len(rows), 4),
        "attribute_recall": round(sum(float(row["attribute_recall"]) for row in rows) / len(rows), 4),
        "caption_pass_rate": round(sum(1 for row in rows if row.get("caption_ok")) / len(rows), 4),
        "description_pass_rate": round(sum(1 for row in rows if row.get("description_ok")) / len(rows), 4),
        "transcript_pass_rate": round(sum(1 for row in rows if row.get("transcript_ok")) / len(rows), 4),
        "forbidden_violations": sum(len(row.get("forbidden_violations") or []) for row in rows),
        "passed_rate": round(sum(1 for row in rows if row.get("passed")) / len(rows), 4),
    }


def evaluate_tagging(cases: Sequence[TaggingCase], actual_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    index = _actual_index(actual_rows)
    rows: list[dict[str, Any]] = []
    for case in cases:
        key = case.asset_ref or case.case_id
        actual = index.get(key) or index.get(case.case_id)
        rows.append(evaluate_tagging_case(case, actual) if actual is not None else _missing_actual(case))
    media_types = sorted({str(case.media_type) for case in cases})
    groups: dict[str, Any] = {"overall": _aggregate_tagging(rows)}
    for media in media_types:
        groups[f"media:{media}"] = _aggregate_tagging([row for row in rows if row["media_type"] == media])
    confirmed = [row for row in rows if row["review_status"] == "confirmed"]
    draft = [row for row in rows if row["review_status"] == "draft"]
    return {
        "rows": rows,
        "groups": groups,
        "confirmed": _aggregate_tagging(confirmed),
        "draft": _aggregate_tagging(draft),
        "summary": {
            "n": len(rows),
            "confirmed": len(confirmed),
            "draft": len(draft),
            "missing_actual": [row["case_id"] for row in rows if not row.get("actual_found")],
            "failed": [row["case_id"] for row in rows if not row.get("passed")],
        },
    }


def tagging_gate_failures(report: Mapping[str, Any], *, gates: Mapping[str, float] | None = None) -> list[str]:
    """只对 confirmed 金标执行目标线；draft 仅提示不阻断。"""
    confirmed = report.get("confirmed") or {}
    if not confirmed or not confirmed.get("n"):
        return []
    thresholds = dict(DEFAULT_TAGGING_GATES if gates is None else gates)
    failures: list[str] = []
    for metric, floor in thresholds.items():
        value = confirmed.get(metric)
        if isinstance(value, (int, float)) and value < floor - 1e-9:
            failures.append(f"打标 {metric}={value:.4f} 低于目标线 {floor:.2f}（n={confirmed['n']}）")
    if int(confirmed.get("required_missing", 0)) > 0:
        failures.append(f"打标 confirmed 金标存在必填缺失或禁用标签：{confirmed['required_missing']} 处")
    if int(confirmed.get("forbidden_violations", 0)) > 0:
        failures.append(f"打标 confirmed 金标存在禁用词违规：{confirmed['forbidden_violations']} 处")
    missing_actual = [
        str(row.get("case_id"))
        for row in report.get("rows", [])
        if row.get("review_status") == "confirmed" and not row.get("actual_found")
    ]
    if missing_actual:
        failures.append(f"打标 confirmed 金标缺少实际结果：{', '.join(missing_actual)}")
    return failures


def _row_issues(row: Mapping[str, Any]) -> list[str]:
    issues: list[str] = []
    if not row.get("actual_found"):
        issues.append("缺少实际结果")
    checks = (
        ("missing_tags", "缺标签"),
        ("extra_tags", "多标签"),
        ("forbidden_tags", "禁用标签"),
        ("attribute_missing", "属性缺失"),
        ("missing_caption_terms", "caption 缺"),
        ("missing_description_terms", "description 缺"),
        ("missing_transcript_terms", "transcript 缺"),
        ("forbidden_violations", "禁用词"),
    )
    for key, label in checks:
        if row.get(key):
            issues.append(f"{label} {row[key]}")
    if not row.get("category_ok"):
        issues.append(f"分类 {row.get('category_actual')!r}≠{row.get('category_expected')!r}")
    return issues


def metadata_completeness(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """只检查字段丰富度与非空率，不做金标对照；所有对照准确率指标固定为 None（防自比假象）。"""
    n = len(rows)

    def rate(pred: Any) -> float | None:
        return round(sum(1 for row in rows if pred(row)) / n, 4) if n else None

    voice_rows = [row for row in rows if str(row.get("category") or "") == "voice"]
    voice_rate = (
        round(sum(1 for row in voice_rows if str(row.get("transcript") or "").strip()) / len(voice_rows), 4)
        if voice_rows
        else None
    )
    return {
        "mode_label": "metadata_quality",
        "n": n,
        "description_min_chars": 80,
        "description_ge_80_rate": rate(lambda row: len(str(row.get("description") or "").strip()) >= 80),
        "tags_ge_3_rate": rate(lambda row: len(row.get("tags") or []) >= 3),
        "extra_keywords_nonempty_rate": rate(lambda row: bool(row.get("extra_keywords"))),
        "attributes_nonempty_rate": rate(lambda row: bool(row.get("attributes"))),
        "voice_transcript_nonempty_rate": voice_rate,
        "voice_cases": len(voice_rows),
        "tag_precision": None,
        "tag_recall": None,
        "tag_f1": None,
        "category_accuracy": None,
        "attribute_recall": None,
        "note": "仅元数据完整度检查，未对照独立打标结果，不代表打标准确率",
    }


def self_export_ratio(
    metadata: Mapping[str, Mapping[str, Any]], actual_rows: Sequence[Mapping[str, Any]]
) -> tuple[int, float]:
    """返回 (能匹配到库内资产的 actual 行数, 其中 tags/caption/description 与当前库完全相同的比例)。"""
    lookup: dict[str, Mapping[str, Any]] = {}
    for key, meta in metadata.items():
        lookup[str(key)] = meta
        if meta.get("asset_id"):
            lookup[str(meta["asset_id"])] = meta
    matched = 0
    identical = 0
    for row in actual_rows:
        meta = None
        for candidate in (row.get("asset_id"), row.get("asset_ref"), row.get("case_id")):
            if candidate is not None and str(candidate) in lookup:
                meta = lookup[str(candidate)]
                break
        if meta is None:
            continue
        matched += 1
        tags_equal = sorted(str(t) for t in (row.get("tags") or [])) == sorted(str(t) for t in (meta.get("tags") or []))
        if (
            tags_equal
            and str(row.get("caption") or "") == str(meta.get("caption") or "")
            and str(row.get("description") or "") == str(meta.get("description") or "")
        ):
            identical += 1
    ratio = identical / matched if matched else 0.0
    return matched, round(ratio, 4)


def render_tagging_markdown(report: Mapping[str, Any], *, verdict: Mapping[str, Any]) -> str:
    if report.get("mode_label") == "metadata_quality":
        return _render_completeness_markdown(report, verdict=verdict)
    groups = report.get("groups", {})
    summary = report.get("summary", {})
    lines = [
        "# Cubby 打标质量评测报告",
        "",
        f"- 生成时间：{report.get('created_at')}",
        f"- 结论：`{verdict.get('label')}`（exit={verdict.get('code')}）",
        f"- 用例：{summary.get('n', 0)} 条（confirmed {summary.get('confirmed', 0)}，draft {summary.get('draft', 0)}）",
        "",
        "## 指标",
        "",
        "| 分组 | 用例 | 标签P | 标签R | 标签F1 | 额外标签率 | 必填缺失 | "
        "分类准确率 | 属性召回 | 描述通过率 | 禁用词违规 | 全部通过率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, group in groups.items():
        if not group or not group.get("n"):
            continue
        lines.append(
            f"| {name} | {group['n']} | {group['tag_precision']:.4f} | {group['tag_recall']:.4f} | "
            f"{group['tag_f1']:.4f} | {group['extra_rate']:.4f} | {group['required_missing']} | "
            f"{group['category_accuracy']:.4f} | {group['attribute_recall']:.4f} | "
            f"{group['description_pass_rate']:.4f} | {group['forbidden_violations']} | {group['passed_rate']:.4f} |"
        )
    failed = summary.get("failed") or []
    lines.extend(["", "## 未通过用例", ""])
    if not failed:
        lines.append("无。")
    else:
        for row in report.get("rows", []):
            if not row.get("passed"):
                issues = _row_issues(row)
                lines.append(f"- {row['case_id']}（{row['review_status']}）：{'；'.join(issues) or '未通过'}")
    return "\n".join(lines).strip() + "\n"


def _render_completeness_markdown(report: Mapping[str, Any], *, verdict: Mapping[str, Any]) -> str:
    def pct(value: Any) -> str:
        return f"{float(value):.2%}" if isinstance(value, (int, float)) else "-"

    lines = [
        "# Cubby 元数据完整度检查报告",
        "",
        "> 本报告只检查元数据字段完整度与非空率，未对照独立打标结果，**不代表打标准确率**。",
        "",
        f"- 生成时间：{report.get('created_at')}",
        f"- 结论：`{verdict.get('label')}`（exit={verdict.get('code')}）",
        f"- 活跃检查样本数：{report.get('n', 0)}",
        "",
        "| 指标 | 结果 |",
        "| --- | ---: |",
        f"| 描述 ≥80 字比例 | {pct(report.get('description_ge_80_rate'))} |",
        f"| 标签 ≥3 个比例 | {pct(report.get('tags_ge_3_rate'))} |",
        f"| 补充关键词非空比例 | {pct(report.get('extra_keywords_nonempty_rate'))} |",
        f"| 属性非空比例 | {pct(report.get('attributes_nonempty_rate'))} |",
        f"| voice 逐字稿非空比例（n={report.get('voice_cases', 0)}） | "
        f"{pct(report.get('voice_transcript_nonempty_rate'))} |",
        "",
        "对照指标 tag_precision / tag_recall / tag_f1 / category_accuracy / attribute_recall 均为 null（未计算）。",
    ]
    for warning in (report.get("checks") or {}).get("warnings", []):
        lines.append(f"- 提示：{warning}")
    return "\n".join(lines).strip() + "\n"
