"""D-097 Phase 0 单元测试（一）：数据集、指标、自检、门禁、校准切分与 B0 纯函数。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from scripts import calibrate_retrieval
from scripts.eval_kit import b0, gates, metrics, selfcheck, tagging
from scripts.eval_kit.dataset import (
    DatasetError,
    FilterCase,
    QueryCase,
    load_query_cases,
    load_tagging_cases,
    write_jsonl,
)


def _q(case_id: str = "q1", **kw: Any) -> QueryCase:
    base: dict[str, Any] = {
        "case_id": case_id,
        "query": "窗台橘猫",
        "difficulty": "medium",
        "media": "image",
        "source": "fixture",
        "review_status": "confirmed",
        "filters": {},
        "must_hit": ("a1",),
        "should_hit": (),
        "must_not": (),
        "zero_hit": False,
    }
    base.update(kw)
    return QueryCase(**base)


def test_dataset_new_fields_and_self_export_guard(tmp_path: Path) -> None:
    path = tmp_path / "q.jsonl"
    write_jsonl(
        path,
        [
            {
                "case_id": "q1",
                "query": "窗台",
                "source": "filename",
                "library_signature": "sig-abc",
                "expected": {
                    "must_hit": ["a1"],
                    "judged_pool": ["a1", "a2"],
                    "relevance_grades": {"a2": 1, "a1": 2, "a3": 0},
                },
            }
        ],
    )
    case = load_query_cases(path)[0]
    assert case.source == "filename" and case.library_signature == "sig-abc"
    assert case.judged_pool == ("a1", "a2")
    assert dict(case.relevance_grades) == {"a1": 2, "a2": 1, "a3": 0}

    for bad_expected in (
        {"relevance_grades": [1, 2]},
        {"relevance_grades": {"a1": 3}},
        {"relevance_grades": {"a1": True}},
        {"relevance_grades": {" ": 1}},
    ):
        write_jsonl(path, [{"case_id": "q1", "query": "猫", "expected": bad_expected}])
        with pytest.raises(DatasetError, match="relevance_grades"):
            load_query_cases(path)
    write_jsonl(path, [{"case_id": "q1", "query": "猫", "library_signature": 12, "expected": {}}])
    with pytest.raises(DatasetError, match="library_signature"):
        load_query_cases(path)

    tags = tmp_path / "t.jsonl"
    write_jsonl(
        tags,
        [
            {
                "case_id": "t1",
                "review_status": "confirmed",
                "gold": {"tags": ["猫"], "derived_from": "current_metadata"},
            }
        ],
    )
    with pytest.raises(DatasetError, match="current_metadata"):
        load_tagging_cases(tags)
    write_jsonl(
        tags,
        [
            {
                "case_id": "t1",
                "review_status": "draft",
                "gold": {"tags": ["猫"], "derived_from": "current_metadata"},
            }
        ],
    )
    assert load_tagging_cases(tags)[0].review_status == "draft"


def test_case_metrics_precision_grades_unjudged_and_miss_zero() -> None:
    case = _q(must_hit=("a1",), should_hit=("a2",))
    m = metrics.case_metrics(case, ["x1", "a2", "x2", "x3", "a1"], 5)
    assert m["hit_at_1"] == 0.0 and m["precision_at_5"] == pytest.approx(0.4)
    assert m["miss_zero"] == 0 and m["partial_judgments"] is True
    assert m["unjudged_at_10"] == pytest.approx(0.3)

    zero_m = metrics.case_metrics(case, [], 0)
    assert zero_m["miss_zero"] == 1 and zero_m["hit_at_1"] == 0.0 and zero_m["precision_at_5"] == 0.0

    pooled_case = _q(
        must_hit=(),
        should_hit=(),
        relevance_grades=(("a1", 2), ("a3", 1)),
        judged_pool=("a1", "a2", "a3"),
    )
    pm = metrics.case_metrics(pooled_case, ["a1", "x1", "a3"], 3)
    assert pm["hit_at_1"] == 1.0 and pm["partial_judgments"] is False
    assert pm["unjudged_at_10"] == pytest.approx(0.1) and pm["recall_at_10"] == 1.0

    override_zero = _q(must_hit=("a1",), relevance_grades=(("a1", 0),))
    om = metrics.case_metrics(override_zero, ["a1"], 1)
    assert om["recall_at_10"] == 0.0 and om["hit_at_1"] == 0.0

    neg = _q("n1", difficulty="negative", must_hit=(), zero_hit=True)
    nm = metrics.case_metrics(neg, [], 0)
    assert nm["hit_at_1"] is None and nm["miss_zero"] is None and nm["partial_judgments"] is None


def test_aggregate_new_fields_and_filter_expected_modes() -> None:
    pos = [_q("q1"), _q("q2", query="猫2")]
    rows = [
        {"case": pos[0], "result": {}, "metrics": metrics.case_metrics(pos[0], ["a1"], 1), "elapsed_ms": 1.0},
        {"case": pos[1], "result": {}, "metrics": metrics.case_metrics(pos[1], [], 0), "elapsed_ms": 2.0},
    ]
    agg = metrics.aggregate_results(rows)
    assert agg["miss_zero_rate"] == 0.5 and agg["miss_zero_count"] == 1 and agg["hit_at_1"] == 0.5
    neg_agg = metrics.aggregate_results([])
    assert neg_agg["hit_at_1"] is None and neg_agg["miss_zero_count"] == 0

    fc = FilterCase("f1", "", {"media_type": "video"}, {"expected_total": 4}, "confirmed", "manual")
    items = [{"asset_id": "v1", "status": "active", "media_type": "video", "tags": [], "technical": {}}]
    assert any(v["rule"] == "expected_total" for v in metrics.filter_case_violations(fc, items, 1))
    assert metrics.filter_case_violations(fc, items, 1, check_frozen_total=False) == []
    dyn_bad = metrics.filter_case_violations(fc, items, 1, expected_total_override=173, check_frozen_total=False)
    assert len(dyn_bad) == 1 and "动态 SQL" in dyn_bad[0]["message"]
    assert metrics.filter_case_violations(fc, items, 1, expected_total_override=1, check_frozen_total=False) == []


def _row_for(case: QueryCase, metric_vals: dict[str, float]) -> dict[str, Any]:
    base_metrics: dict[str, Any] = {name: 1.0 for name in metrics.POSITIVE_METRICS}
    base_metrics.update({"passed": True})
    base_metrics.update(metric_vals)
    return {
        "case": {"case_id": case.case_id, "difficulty": case.difficulty, "media": case.media},
        "metrics": base_metrics,
    }


def test_paired_bootstrap_regressions_and_per_case_map() -> None:
    cases = [_q(f"q{i}") for i in range(20)]
    cur_all_worse = [_row_for(c, {m: 0.0 for m in metrics.POSITIVE_METRICS}) for c in cases]
    base_map = metrics.per_case_metrics_map([_row_for(c, {}) for c in cases])
    res = metrics.paired_bootstrap_regressions(cur_all_worse, base_map)
    assert res["method"] == "paired_bootstrap" and len(res["regressions"]) >= len(metrics.POSITIVE_METRICS)
    assert all(item["ci_high"] < 0 for item in res["regressions"])

    # 配对差值正负各半（一半涨一半跌），均值不变，不构成显著回归。
    alternating_base = dict(base_map)
    for i, c in enumerate(cases):
        alternating_base[c.case_id] = {
            **alternating_base[c.case_id],
            "hit_at_1": 0.0 if i % 2 else 1.0,
        }
    mixed = [_row_for(c, {"hit_at_1": 1.0 if i % 2 else 0.0}) for i, c in enumerate(cases)]
    res_mix = metrics.paired_bootstrap_regressions(mixed, alternating_base)
    assert not [r for r in res_mix["regressions"] if r["metric"] == "hit_at_1"]

    # 配对数 < min_pairs 只展示不判回归。
    few = metrics.paired_bootstrap_regressions(cur_all_worse[:5], base_map)
    assert few["regressions"] == [] and few["deltas"]

    neg_metrics = metrics.case_metrics(_q("n1", difficulty="negative", must_hit=(), zero_hit=True), ["bad"], 1)
    obj_items = [
        {
            "case": _q(f"n{i}", difficulty="negative", must_hit=(), zero_hit=True),
            "metrics": neg_metrics,
        }
        for i in range(10)
    ]
    neg_bases = {f"n{i}": {"passed": 1.0} for i in range(10)}
    neg_res = metrics.paired_bootstrap_regressions(obj_items, neg_bases)
    assert any(item["metric"] == "passed" and item["group"] == "negative" for item in neg_res["regressions"])


def test_selfcheck_source_tiers_slice_mode_and_grade_refs() -> None:
    meta = {
        "a1": {
            "media_type": "image",
            "category": "",
            "status": "active",
            "caption": "窗台橘猫晒太阳的午后",
            "description": "一只橘猫在窗台晒太阳的午后温暖治愈画面构图光影细腻",
            "tags": ["橘猫", "窗台"],
            "extra_keywords": [],
        },
        "a2": {
            "media_type": "audio",
            "category": "bgm",
            "status": "active",
            "caption": "音乐",
            "description": "钢琴曲",
        },
    }

    def resolve(ref: str) -> str | None:
        return ref if ref in meta else None

    usage_q = _q("u1", query="窗台橘猫晒太阳的午后", source="usage")
    neg = _q("n1", query="鲸鱼", difficulty="negative", must_hit=(), zero_hit=True)
    errors, _ = selfcheck.check_query_cases(
        [usage_q, neg], meta_by_id=meta, resolve=resolve, library_media_types={"image", "audio"}
    )
    assert not any("泄漏" in e or "重合" in e for e in errors)

    # 构造一个 3-gram 重合约在 (0.6, 0.85] 区间的 variant 查询
    text = str(meta["a1"]["description"])
    mid_query = None
    for cut in range(2, 12):
        candidate = text[cut : cut + 12] + "全新词语"
        ratio = selfcheck.ngram_containment(candidate, selfcheck._leak_corpus_text(meta["a1"]))
        if selfcheck.LEAK_CONTAINMENT < ratio <= selfcheck.LEAK_BLOCK_CONTAINMENT:
            mid_query = candidate
            break
    assert mid_query is not None
    mid_case = _q("v1", query=mid_query, source="variant")
    errors, warnings = selfcheck.check_query_cases(
        [mid_case, neg], meta_by_id=meta, resolve=resolve, library_media_types={"image", "audio"}
    )
    assert errors and any("未覆盖库内媒体类型" in e for e in errors)
    assert any("字面重合偏高" in w for w in warnings)

    # slice_mode 放宽未覆盖媒体类型与缺少负例，但正例必须有相关引用
    slice_only = _q("s1", query="橘猫", source="usage")
    errors, warnings = selfcheck.check_query_cases(
        [slice_only], meta_by_id=meta, resolve=resolve, library_media_types={"image", "audio"}, slice_mode=True
    )
    assert errors == [] and any("专项切片模式" in w for w in warnings)

    grades_only = _q("g1", must_hit=(), should_hit=(), relevance_grades=(("a1", 2),), source="usage")
    errors, _ = selfcheck.check_query_cases(
        [grades_only, neg], meta_by_id=meta, resolve=resolve, library_media_types={"image"}
    )
    assert not any("没有可解析" in e for e in errors)
    bad_ref = _q("g2", must_hit=(), should_hit=(), judged_pool=("ghost",))
    errors, _ = selfcheck.check_query_cases(
        [bad_ref, neg], meta_by_id=meta, resolve=resolve, library_media_types={"image"}
    )
    assert any("judged_pool 引用不存在" in e for e in errors)


def test_gates_negative_zero_tolerance_and_must_hit_miss() -> None:
    neg_fail = _q("n1", difficulty="negative", must_hit=(), zero_hit=True)
    neg_row = {
        "case": {
            "case_id": "n1",
            "difficulty": "negative",
            "review_status": "confirmed",
            "expected": {"zero_hit": True},
        },
        "result": {"top": [{"asset_id": "bad"}], "total": 1},
        "metrics": metrics.case_metrics(neg_fail, ["bad"], 1),
    }
    failures, _ = gates.confirmed_gate_failures([neg_row])
    assert any("negative_pass_rate" in f for f in failures)

    # confirmed 正例 must_hit 在 Top10 全漏时即便组内只有 1 条也阻断
    pos = _q("p1", must_hit=("a1", "a2"))
    pos_row = {
        "case": {
            "case_id": "p1",
            "difficulty": "medium",
            "media": "image",
            "review_status": "confirmed",
            "expected": {"must_hit": ["a1", "a2"]},
        },
        "result": {"top": [{"asset_id": "x"}], "total": 1},
        "metrics": metrics.case_metrics(pos, ["x"], 1),
    }
    failures, _ = gates.confirmed_gate_failures([pos_row])
    assert any("关键用例回退" in f and "p1" in f for f in failures)

    # QueryCase 对象形式且 must_hit 有 1 个命中则不触发关键用例阻断
    obj_row = {"case": pos, "result": {"top": [{"asset_id": "a2"}]}, "metrics": metrics.case_metrics(pos, ["a2"], 1)}
    failures, _ = gates.confirmed_gate_failures([obj_row])
    assert not any("关键用例回退" in f for f in failures)

    draft_row = {**pos_row, "case": {**pos_row["case"], "review_status": "draft"}}
    assert gates.confirmed_gate_failures([draft_row])[0] == []


def test_b0_pure_helpers() -> None:
    assert b0.is_ime_fragment("lv'y") is True
    assert b0.is_ime_fragment("桌子上you动物") is True
    assert b0.is_ime_fragment("桌面桌面") is False and b0.is_ime_fragment("vlog") is False
    assert b0.looks_like_pure_pinyin("chuang") is True
    assert b0.looks_like_pure_pinyin("vlog") is False and b0.looks_like_pure_pinyin("lu") is False

    meta = {
        "a1": {
            "status": "active",
            "media_type": "image",
            "caption": "橘猫",
            "tags": ["猫"],
            "technical": {"source_filename": "cat_窗台午后阳光特写_2026.png"},
        },
        "a2": {
            "status": "inactive",
            "media_type": "image",
            "caption": "船",
            "tags": [],
            "technical": {"source_filename": "boat_scene_extra.mp4"},
        },
        "a3": {
            "status": "active",
            "media_type": "video",
            "caption": "视频",
            "tags": ["scene"],
            "technical": {"source_filename": "ab.mp4"},
        },
        "a4": {
            "status": "active",
            "media_type": "video",
            "caption": "江边船影",
            "tags": ["船"],
            "technical": {"source_filename": "船.mp4"},
        },
    }
    assert b0.extract_filename_fragment(meta["a1"]) == "窗台午后阳光特写"
    assert b0.extract_filename_fragment(meta["a3"]) is None

    fn_cases = b0.build_filename_cases(meta)
    assert [c["expected"]["must_hit"] for c in fn_cases] == [["a1"]]
    assert all(c["source"] == "filename" and c["review_status"] == "confirmed" for c in fn_cases)

    lit_cases = b0.build_literal_cases(meta, chars=("船", "猫", "不存在"))
    by_q = {c["query"]: c for c in lit_cases}
    assert set(by_q) == {"船", "猫"}
    assert by_q["猫"]["expected"]["must_hit"] == ["a1"]
    assert by_q["船"]["expected"]["must_hit"] == ["a4"] and by_q["船"]["expected"]["judged_pool"] == ["a4"]

    tmpl = b0.build_pooled_template(
        [
            {
                "query": "旅游",
                "results": [
                    {"asset_id": "a1", "caption": "一", "media_type": "image", "category": ""},
                    {"asset_id": "a1", "caption": "一", "media_type": "image", "category": ""},
                    {"asset_id": "a4", "caption": "二", "media_type": "video", "category": "clip"},
                ],
            },
            {"query": "  ", "results": []},
        ],
        "sig123",
    )
    assert len(tmpl) == 1 and tmpl[0]["review_status"] == "draft"
    assert tmpl[0]["expected"]["judged_pool"] == ["a1", "a4"] and tmpl[0]["library_signature"] == "sig123"


def test_metadata_completeness_and_self_export_ratio() -> None:
    rows = [
        {
            "category": "voice",
            "description": "字" * 90,
            "tags": ["a", "b", "c"],
            "extra_keywords": ["k"],
            "attributes": {"x": 1},
            "transcript": "话",
        },
        {
            "category": "bgm",
            "description": "短",
            "tags": ["a"],
            "extra_keywords": [],
            "attributes": {},
            "transcript": "",
        },
    ]
    comp = tagging.metadata_completeness(rows)
    assert comp["n"] == 2 and comp["tag_f1"] is None and comp["category_accuracy"] is None
    assert comp["description_ge_80_rate"] == 0.5 and comp["voice_transcript_nonempty_rate"] == 1.0
    md = tagging.render_tagging_markdown(
        {**comp, "checks": {"warnings": ["w"]}, "created_at": "t"}, verdict={"label": "pass", "code": 0}
    )
    assert "不代表打标准确率" in md and "元数据完整度检查" in md

    metadata = {
        "a1": {"asset_id": "a1", "caption": "猫", "description": "长毛猫", "tags": ["猫"]},
        "a2": {"asset_id": "a2", "caption": "狗", "description": "小狗", "tags": ["狗"]},
        "a3": {"asset_id": "a3", "caption": "鸟", "description": "小鸟", "tags": ["鸟"]},
    }
    same = [
        {"asset_id": aid, "caption": m["caption"], "description": m["description"], "tags": m["tags"]}
        for aid, m in metadata.items()
    ]
    matched, ratio = tagging.self_export_ratio(metadata, same)
    assert matched == 3 and ratio == 1.0
    changed = [{**r, "tags": ["不同标签"]} for r in same]
    _m2, ratio2 = tagging.self_export_ratio(metadata, changed)
    assert ratio2 == 0.0
    assert tagging.self_export_ratio(metadata, [{"asset_id": "unknown"}]) == (0, 0.0)


def test_calibration_split_by_cluster_and_ratio_guard() -> None:
    results: list[dict[str, Any]] = []
    for i in range(24):
        case = {"case_id": f"c{i}", "expected": {"must_hit": [f"asset_{i // 2}"]}}
        results.append({"case": case, "metrics": {}})

    train, val, note = calibrate_retrieval._split_results(results, 0.7)
    assert train and val and "切分" in note
    assignment = {}
    for bucket_name, subset in (("train", train), ("val", val)):
        for entry in subset:
            key = entry["case"]["expected"]["must_hit"][0]
            assert assignment.setdefault(key, bucket_name) == bucket_name

    train2, val2, _ = calibrate_retrieval._split_results(results, 0.7)
    assert [r["case"]["case_id"] for r in train] == [r["case"]["case_id"] for r in train2]
    assert [r["case"]["case_id"] for r in val] == [r["case"]["case_id"] for r in val2]

    full, empty, _ = calibrate_retrieval._split_results(results, 1.0)
    assert len(full) == len(results) and empty == []
    small_full, small_empty, _ = calibrate_retrieval._split_results(results[:5], 0.7)
    assert len(small_full) == 5 and small_empty == []
    with pytest.raises(ValueError, match="train-ratio"):
        calibrate_retrieval._split_results(results, 0.0)
