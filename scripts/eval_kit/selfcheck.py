"""评测集自检：引用存在性、覆盖、泄漏、重复与结果区分度检查（docs/05 §2）。"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from scripts.eval_kit.dataset import FilterCase, QueryCase
from scripts.eval_kit.metrics import case_field

LEAK_CONTAINMENT = 0.6
LEAK_BLOCK_CONTAINMENT = 0.85
LEAK_MIN_QUERY_CHARS = 8
LEAK_CHECK_SOURCES = ("fixture", "variant")
_STRIP_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
_FILTER_ASSERT_KEYS = (
    "media_type",
    "category",
    "tags",
    "exclude_tags",
    "status",
    "duration_min",
    "duration_max",
    "limit",
    "offset",
)


def _clean(text: str) -> str:
    return _STRIP_RE.sub("", text.casefold())


def ngram_containment(query: str, text: str, n: int = 3) -> float:
    """query 的字符 n-gram 有多大比例出现在 description/caption 中。"""
    q_clean = _clean(query)
    t_clean = _clean(text)
    if len(q_clean) < n or len(t_clean) < n:
        return 0.0
    qgrams = {q_clean[index : index + n] for index in range(len(q_clean) - n + 1)}
    tgrams = {t_clean[index : index + n] for index in range(len(t_clean) - n + 1)}
    return len(qgrams & tgrams) / len(qgrams)


def _resolved_ids(case: QueryCase, resolve: Callable[[str], str | None]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    resolved: list[str] = []
    for field_name, refs in (
        ("must_hit", case.must_hit),
        ("should_hit", case.should_hit),
        ("must_not", case.must_not),
        ("judged_pool", getattr(case, "judged_pool", ()) or ()),
    ):
        for ref in refs:
            asset_id = resolve(ref)
            if asset_id is None:
                errors.append(f"{case.case_id} 的 {field_name} 引用不存在：{ref}")
            elif field_name not in ("must_not", "judged_pool"):
                resolved.append(asset_id)
    for ref, grade in getattr(case, "relevance_grades", ()) or ():
        asset_id = resolve(ref)
        if asset_id is None:
            errors.append(f"{case.case_id} 的 relevance_grades 引用不存在：{ref}")
        elif grade > 0:
            resolved.append(asset_id)
    return resolved, errors


def _check_refs_and_structure(
    cases: Sequence[QueryCase],
    resolve: Callable[[str], str | None],
) -> tuple[list[str], list[str], set[str], list[tuple[QueryCase, list[str]]]]:
    errors: list[str] = []
    warnings: list[str] = []
    covered_media: set[str] = set()
    resolved_cases: list[tuple[QueryCase, list[str]]] = []
    seen_ids: set[str] = set()
    seen_queries: set[tuple[str, str]] = set()
    for case in cases:
        if case.case_id in seen_ids:
            errors.append(f"重复 case_id：{case.case_id}")
        seen_ids.add(case.case_id)
        query_key = (case.query.strip().casefold(), repr(sorted(case.filters.items())))
        if query_key in seen_queries:
            errors.append(f"重复查询（同 query 与 filters）：{case.case_id}")
        seen_queries.add(query_key)
        relevant_ids, ref_errors = _resolved_ids(case, resolve)
        errors.extend(ref_errors)
        resolved_cases.append((case, relevant_ids))
        must_not_ids = {resolve(ref) for ref in case.must_not} - {None}
        relevant_set = set(relevant_ids)
        if case.difficulty == "negative":
            if not case.zero_hit and not case.must_not:
                errors.append(f"{case.case_id} 是负例，但未声明 expected.zero_hit 或 expected.must_not")
            if relevant_ids:
                errors.append(f"{case.case_id} 是负例，却设置了 must_hit/should_hit")
        else:
            if not relevant_set:
                errors.append(f"{case.case_id} 是正例，但没有可解析的 must_hit/should_hit")
            overlap = relevant_set & must_not_ids
            if overlap:
                errors.append(f"{case.case_id} 的 must_not 与相关集重叠：{sorted(overlap)}")
    return errors, warnings, covered_media, resolved_cases


def _leak_corpus_text(meta: Mapping[str, Any]) -> str:
    tags = " ".join(str(item) for item in meta.get("tags") or [])
    extra = " ".join(str(item) for item in meta.get("extra_keywords") or [])
    return f"{meta.get('caption', '')} {meta.get('description', '')} {tags} {extra}"


def _leak_messages(
    resolved_cases: Sequence[tuple[QueryCase, list[str]]],
    meta_by_id: Mapping[str, Mapping[str, Any]],
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    for case, relevant_ids in resolved_cases:
        # usage/manual/failure/filename 均非机械截取描述派生；usage 真实用户输入与后写描述重合是好事，豁免泄漏检查。
        if case.source not in LEAK_CHECK_SOURCES:
            continue
        if case.difficulty == "negative" or len(_clean(case.query)) < LEAK_MIN_QUERY_CHARS:
            continue
        for asset_id in relevant_ids:
            meta = meta_by_id.get(asset_id)
            if not meta:
                continue
            ratio = ngram_containment(case.query, _leak_corpus_text(meta))
            if ratio > LEAK_BLOCK_CONTAINMENT:
                message = (
                    f"{case.case_id} 疑似泄漏：query 与目标元数据 3-gram 重合约 {ratio:.2f}"
                    f"（> {LEAK_BLOCK_CONTAINMENT}）"
                )
                if case.review_status == "confirmed":
                    errors.append(message)
                else:
                    warnings.append(f"{message}（draft）")
            elif ratio > LEAK_CONTAINMENT:
                warnings.append(
                    f"{case.case_id} 字面重合偏高：3-gram 重合约 {ratio:.2f}"
                    f"（{LEAK_CONTAINMENT}–{LEAK_BLOCK_CONTAINMENT}），请确认非截取描述机械派生"
                )
    return errors, warnings


def _coverage_issues(
    resolved_cases: Sequence[tuple[QueryCase, list[str]]],
    meta_by_id: Mapping[str, Mapping[str, Any]],
    library_media_types: set[str],
    *,
    slice_mode: bool = False,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    covered_media: set[str] = set()
    covered_categories: set[tuple[str, str]] = set()
    for case, relevant_ids in resolved_cases:
        if case.difficulty == "negative":
            continue
        for asset_id in relevant_ids:
            meta = meta_by_id.get(asset_id)
            if meta:
                covered_media.add(str(meta["media_type"]))
                covered_categories.add((str(meta["media_type"]), str(meta["category"])))
    missing_media = sorted(library_media_types - covered_media)
    if missing_media:
        message = f"评测集未覆盖库内媒体类型：{', '.join(missing_media)}"
        if slice_mode:
            warnings.append(f"{message}（专项切片模式，仅警告）")
        else:
            errors.append(message)
    category_counts: dict[tuple[str, str], int] = {}
    for meta in meta_by_id.values():
        if meta.get("status") == "active":
            key = (str(meta["media_type"]), str(meta["category"]))
            category_counts[key] = category_counts.get(key, 0) + 1
    uncovered = sorted(key for key, count in category_counts.items() if count >= 2 and key not in covered_categories)
    if uncovered:
        warnings.append(f"评测集未覆盖以下（媒体类型, 分类）：{uncovered}")
    return errors, warnings


def _check_leaks_and_coverage(
    cases: Sequence[QueryCase],
    resolved_cases: Sequence[tuple[QueryCase, list[str]]],
    *,
    meta_by_id: Mapping[str, Mapping[str, Any]],
    library_media_types: set[str],
    slice_mode: bool = False,
) -> tuple[list[str], list[str]]:
    del cases
    leak_errors, leak_warnings = _leak_messages(resolved_cases, meta_by_id)
    coverage_errors, coverage_warnings = _coverage_issues(
        resolved_cases, meta_by_id, library_media_types, slice_mode=slice_mode
    )
    return leak_errors + coverage_errors, leak_warnings + coverage_warnings


def check_query_cases(
    cases: Sequence[QueryCase],
    *,
    meta_by_id: Mapping[str, Mapping[str, Any]],
    resolve: Callable[[str], str | None],
    library_media_types: set[str],
    slice_mode: bool = False,
) -> tuple[list[str], list[str]]:
    """返回 (errors, warnings)；confirmed 用例的阻断级泄漏/引用错误会阻断评测，slice_mode 放宽覆盖与负例必需。"""
    errors, warnings, _covered, resolved_cases = _check_refs_and_structure(cases, resolve)
    leak_errors, coverage_warnings = _check_leaks_and_coverage(
        cases,
        resolved_cases,
        meta_by_id=meta_by_id,
        library_media_types=library_media_types,
        slice_mode=slice_mode,
    )
    errors.extend(leak_errors)
    warnings.extend(coverage_warnings)
    if not cases:
        errors.append("查询评测集为空")
    if not any(case.difficulty == "negative" for case in cases):
        if slice_mode:
            warnings.append("查询评测集不含负例（专项切片模式，仅警告）")
        else:
            errors.append("查询评测集缺少负例")
    draft_count = sum(1 for case in cases if case.review_status == "draft")
    if draft_count:
        warnings.append(f"包含 {draft_count} 条 draft 用例；目标线门禁仅对 confirmed 用例生效")
    return errors, warnings


def check_filter_cases(cases: Sequence[FilterCase]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    seen: set[str] = set()
    if not cases:
        errors.append("过滤合规集为空")
    for case in cases:
        if case.case_id in seen:
            errors.append(f"重复过滤用例 case_id：{case.case_id}")
        seen.add(case.case_id)
        if not case.filters:
            errors.append(f"{case.case_id} 的 filters 为空")
        has_filter_assert = any(key in case.filters for key in _FILTER_ASSERT_KEYS)
        has_expect_assert = any(key in case.expect for key in ("min_items", "expected_total", "forbid_ids"))
        if not has_filter_assert and not has_expect_assert:
            errors.append(f"{case.case_id} 没有任何可校验的过滤或期望条件")
    return errors, []


def post_run_warnings(
    results: Sequence[Mapping[str, Any]],
    groups: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    """结果自检：区分度过低（too_easy）或全部零命中（疑似 bad_label）。"""
    warnings: list[str] = []
    positives = [item for item in results if case_field(item, "difficulty") != "negative"]
    for group_name in (
        "positive",
        *sorted(key for key in groups if key.startswith("difficulty:") and not key.endswith("negative")),
    ):
        group = groups.get(group_name)
        if not group or int(group.get("positive_n", 0)) < 5:
            continue
        if all(
            float(group.get(metric, 0.0)) >= 1.0 - 1e-9
            for metric in ("hit_rate_at_5", "recall_at_10", "mrr_at_10", "ndcg_at_10")
        ):
            warnings.append(f"too_easy：{group_name} 组 {group['positive_n']} 条正向查询四项指标均为 1.0")
    for difficulty in ("easy", "medium", "hard"):
        subset = [item for item in positives if case_field(item, "difficulty") == difficulty]
        if len(subset) >= 5 and all(int(item["result"]["total"]) == 0 for item in subset):
            warnings.append(f"bad_label_suspect：{difficulty} 组全部零命中，请检查金标或素材是否存在")
    return warnings
