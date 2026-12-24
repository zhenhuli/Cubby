"""评测体系核心单元测试：数据集、指标、自检、失败归因、门禁与报告。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from scripts.eval_kit import failure_analysis, gates, metrics, report, selfcheck
from scripts.eval_kit.dataset import (
    DatasetError,
    FilterCase,
    QueryCase,
    file_sha256,
    load_filter_cases,
    load_query_cases,
    load_tagging_cases,
    read_json,
    read_jsonl,
    write_json,
    write_jsonl,
)


def _query(case_id: str = "q1", **overrides: Any) -> QueryCase:
    base: dict[str, Any] = {
        "case_id": case_id,
        "query": "窗台橘猫",
        "difficulty": "medium",
        "media": "image",
        "source": "fixture",
        "review_status": "confirmed",
        "filters": {},
        "must_hit": ("a1",),
        "should_hit": ("a2",),
        "must_not": (),
        "zero_hit": False,
    }
    base.update(overrides)
    return QueryCase(**base)


def _row(query: QueryCase, top: list[str], total: int | None = None, elapsed: float = 10.0) -> dict[str, Any]:
    return {
        "case": query,
        "result": {"total": len(top) if total is None else total, "top": [{"asset_id": x} for x in top]},
        "metrics": metrics.case_metrics(query, top, len(top) if total is None else total),
        "elapsed_ms": elapsed,
        "diagnostics": {},
    }


def test_dataset_roundtrip_and_validation(tmp_path: Path) -> None:
    queries = tmp_path / "q.jsonl"
    write_jsonl(
        queries,
        [
            {
                "case_id": "q1",
                "query": "橘猫",
                "expected": {"must_hit": ["a1"], "should_hit": [" a2 ", ""]},
                "filters": {"media_type": "image"},
            },
            {"case_id": "q2", "query": "鲸鱼", "difficulty": "negative", "expected": {"zero_hit": True}},
        ],
    )
    cases = load_query_cases(queries)
    assert cases[0].difficulty == "medium" and cases[0].media == "mixed"
    assert cases[0].must_hit == ("a1",) and cases[0].should_hit == ("a2",)
    assert cases[1].zero_hit is True and cases[1].must_hit == ()

    filters = tmp_path / "f.jsonl"
    write_jsonl(filters, [{"case_id": "f1", "query": "  ", "filters": {"media_type": "audio"}, "expect": {}}])
    filter_cases = load_filter_cases(filters)
    assert (
        filter_cases[0].query == ""
        and filter_cases[0].review_status == "confirmed"
        and filter_cases[0].source == "manual"
    )

    tags = tmp_path / "t.jsonl"
    write_jsonl(tags, [{"case_id": "t1", "gold": {"tags": ["猫"]}}])
    tag_cases = load_tagging_cases(tags)
    assert tag_cases[0].media_type == "image" and tag_cases[0].gold["tags"] == ["猫"]

    with pytest.raises(DatasetError, match=r"金标|非空"):
        write_jsonl(tags, [{"case_id": "t1", "gold": {"tags": []}}])
        load_tagging_cases(tags)
    with pytest.raises(DatasetError, match=r"difficulty|非法"):
        write_jsonl(queries, [{"case_id": "q1", "query": "猫", "difficulty": "extreme", "expected": {}}])
        load_query_cases(queries)
    with pytest.raises(DatasetError, match="JSON 解析失败"):
        queries.write_text("{bad", encoding="utf-8")
        read_jsonl(queries)
    with pytest.raises(DatasetError, match="JSON 对象"):
        queries.write_text("[1]\n", encoding="utf-8")
        read_jsonl(queries)
    with pytest.raises(DatasetError, match=r"无法读取文件|JSON"):
        read_json(tmp_path / "missing.json")
    payload = {"a": [1, 2]}
    write_json(tmp_path / "x.json", payload)
    assert read_json(tmp_path / "x.json") == payload
    assert file_sha256(tmp_path / "x.json") == file_sha256(tmp_path / "x.json")


def test_metrics_positive_and_negative() -> None:
    positive = _query()
    result = metrics.case_metrics(positive, ["x", "a2", "a1"], 3)
    assert result["hit_rate_at_5"] == 1.0
    assert result["recall_at_10"] == 1.0
    assert result["mrr_at_10"] == pytest.approx(0.5)
    assert 0.0 < result["ndcg_at_10"] < 1.0
    assert result["passed"] is True

    partial = metrics.case_metrics(positive, ["a1"], 1)
    assert partial["recall_at_10"] == pytest.approx(0.5) and partial["passed"] is False

    negative = _query("n1", difficulty="negative", must_hit=(), should_hit=(), zero_hit=True)
    assert metrics.case_metrics(negative, [], 0)["passed"] is True
    violated = metrics.case_metrics(negative, ["x"], 1)
    assert violated["passed"] is False and violated["zero_hit_ok"] is False
    assert metrics.case_metrics(negative, ["x"], 1)["passed"] is False
    must_not = _query("q2", must_not=("bad",))
    assert metrics.case_metrics(must_not, ["bad"], 1)["must_not_violations"] == ["bad"]


def test_aggregate_groups_and_regression_threshold() -> None:
    cases = [_query(f"q{i}", difficulty="easy") for i in range(6)]
    cases.append(_query("n1", difficulty="negative", must_hit=(), should_hit=(), zero_hit=True))
    results = [
        _row(case, [] if case.difficulty == "negative" else ["a1", "a2"], elapsed=float(i))
        for i, case in enumerate(cases)
    ]
    groups = metrics.group_results(results)
    assert groups["overall"]["n"] == 7
    assert groups["positive"]["hit_rate_at_5"] == 1.0
    assert groups["negative"]["negative_pass_rate"] == 1.0
    assert groups["difficulty:easy"]["positive_n"] == 6
    assert groups["media:image"]["positive_n"] == 6
    assert metrics.p95([1, 2, 3, 4, 5]) == 5.0 and metrics.p95([]) == 0.0

    baseline = {"difficulty:easy": {**groups["difficulty:easy"], "hit_rate_at_5": 1.0}}
    current = {
        "difficulty:easy": {
            **groups["difficulty:easy"],
            "hit_rate_at_5": 0.8,
            "n": 6,
        }
    }
    comparison = metrics.compare_groups(current, baseline, threshold=0.05)
    assert comparison["regressions"] and comparison["regressions"][0]["metric"] == "hit_rate_at_5"
    small = metrics.compare_groups(
        {"difficulty:easy": {**current["difficulty:easy"], "n": 2}}, baseline, threshold=0.05
    )
    assert small["regressions"] == [] and small["deltas"]
    empty = metrics.compare_groups(current, {})
    assert empty["deltas"] == []


def test_filter_case_violations_rules() -> None:
    case = FilterCase(
        case_id="f1",
        query="",
        filters={
            "media_type": "audio",
            "category": "bgm",
            "tags": ["治愈", "自然"],
            "exclude_tags": ["夜晚"],
            "duration_min": 30.0,
            "duration_max": 120.0,
            "limit": 2,
            "offset": 0,
        },
        expect={"min_items": 3, "expected_total": 7, "forbid_ids": ["bad"]},
        review_status="confirmed",
        source="manual",
    )
    items = [
        {
            "asset_id": "bad",
            "status": "active",
            "media_type": "image",
            "category": "sfx",
            "tags": ["夜晚", "治愈"],
            "technical": {"duration": 10.0},
        },
        {
            "asset_id": "a2",
            "status": "active",
            "media_type": "audio",
            "category": "bgm",
            "tags": ["治愈"],
            "technical": {},
        },
        {
            "asset_id": "a3",
            "status": "active",
            "media_type": "audio",
            "category": "bgm",
            "tags": ["治愈"],
            "technical": {"duration": 200.0},
        },
    ]
    violations = metrics.filter_case_violations(case, items, 2)
    rules = {entry["rule"] for entry in violations}
    assert {
        "filter_media_type",
        "filter_category",
        "tags_missing",
        "exclude_tags",
        "duration_missing",
        "duration_min",
        "duration_max",
        "limit",
        "pagination_total",
        "min_items",
        "expected_total",
        "forbid_ids",
    } <= rules

    ok_case = FilterCase(
        case_id="f2",
        query="",
        filters={"media_type": "audio", "limit": 20},
        expect={},
        review_status="confirmed",
        source="manual",
    )
    ok_items = [{"asset_id": f"a{i}", "status": "active", "media_type": "audio", "tags": []} for i in range(2)]
    assert metrics.filter_case_violations(ok_case, ok_items, 2) == []
    dup = metrics.filter_case_violations(ok_case, [ok_items[0], ok_items[0]], 2)
    assert {entry["rule"] for entry in dup} == {"duplicate_items"}


def test_selfcheck_queries_leaks_refs_and_warnings() -> None:
    meta = {
        "a1": {
            "media_type": "image",
            "category": "photo",
            "status": "active",
            "caption": "窗台橘猫晒太阳的午后",
            "description": "一只橘猫在窗台晒太阳的午后",
        },
        "a2": {
            "media_type": "audio",
            "category": "bgm",
            "status": "active",
            "caption": "清晨钢琴",
            "description": "轻快音乐",
        },
    }

    def resolve(ref: str) -> str | None:
        return ref if ref in meta else None

    good = _query("q1", query="橘猫", should_hit=())
    negative = _query("n1", query="鲸鱼", difficulty="negative", must_hit=(), should_hit=(), zero_hit=True)
    errors, warnings = selfcheck.check_query_cases(
        [good, negative], meta_by_id=meta, resolve=resolve, library_media_types={"image", "audio"}
    )
    assert any("未覆盖库内媒体类型" in e for e in errors)
    assert warnings == []

    leak_query = "窗台橘猫晒太阳的午后"
    leak = _query("q2", query=leak_query, must_hit=("a1",), should_hit=())
    errors, _ = selfcheck.check_query_cases(
        [leak, negative], meta_by_id=meta, resolve=resolve, library_media_types={"image"}
    )
    assert any("疑似泄漏" in e for e in errors)
    draft_leak = _query("q3", query=leak_query, must_hit=("a1",), should_hit=(), review_status="draft")
    errors, warnings = selfcheck.check_query_cases(
        [draft_leak, negative], meta_by_id=meta, resolve=resolve, library_media_types={"image"}
    )
    assert not any("疑似泄漏" in e for e in errors)
    assert any("draft" in w for w in warnings)

    bad = _query("q4", must_hit=("missing",), should_hit=())
    dup = _query("q4", query=leak_query, must_hit=("a1",), should_hit=())
    neg_bad = _query("n2", difficulty="negative", must_hit=("a1",), should_hit=())
    errors, _ = selfcheck.check_query_cases(
        [bad, dup, neg_bad], meta_by_id=meta, resolve=resolve, library_media_types={"image"}
    )
    assert any("重复 case_id" in e for e in errors)
    assert any("引用不存在" in e for e in errors)
    assert any("负例，却设置了" in e for e in errors)
    errors, _ = selfcheck.check_query_cases([], meta_by_id=meta, resolve=resolve, library_media_types=set())
    assert any("为空" in e for e in errors) and any("缺少负例" in e for e in errors)

    assert selfcheck.ngram_containment("窗台橘猫", "窗台橘猫") == pytest.approx(1.0)
    assert selfcheck.ngram_containment("ab", "abc") == 0.0

    filter_cases = [
        FilterCase("f1", "", {}, {}, "confirmed", "manual"),
        FilterCase("f1", "", {"media_type": "image"}, {}, "confirmed", "manual"),
    ]
    errors, warnings = selfcheck.check_filter_cases(filter_cases)
    assert any("重复过滤" in e for e in errors) and any("filters 为空" in e for e in errors)
    assert warnings == [] and selfcheck.check_filter_cases([])[0] == ["过滤合规集为空"]


def test_post_run_warnings_flags_too_easy_and_bad_label() -> None:
    easy_cases = [_query(f"e{i}", difficulty="easy", query=f"橘猫{i}") for i in range(5)]
    results = [_row(case, ["a1", "a2"]) for case in easy_cases]
    groups = metrics.group_results(results)
    warnings = selfcheck.post_run_warnings(results, groups)
    assert any("too_easy" in w for w in warnings)

    zero_cases = [_query(f"z{i}", difficulty="hard", query=f"鲸鱼{i}") for i in range(5)]
    zero_results = [_row(case, []) for case in zero_cases]
    zero_groups = metrics.group_results(zero_results)
    warnings = selfcheck.post_run_warnings(zero_results, zero_groups)
    assert any("bad_label_suspect" in w for w in warnings)


def test_failure_attribution_categories() -> None:
    meta = {
        "a1": {"media_type": "image", "category": "photo", "tags": ["猫"], "status": "active"},
        "a2": {"media_type": "audio", "category": "bgm", "tags": ["夜"], "status": "inactive"},
    }
    case = _query("q1", must_hit=("a1",), should_hit=())
    item = _row(case, ["x"])
    item["diagnostics"] = {
        "candidate_count": 2,
        "candidates": {"a1": {"admitted": False, "gate": {"text_sim": 0.3, "text_floor": 0.48}}},
    }
    category, detail = failure_analysis.attribute_failure(case, item, meta_by_id=meta, filters={})
    assert category == "gate_rejected" and "0.3" in (detail or "")

    item["diagnostics"]["candidates"]["a1"] = {"admitted": True, "final_rank": 15, "features": {"score": 0.2}}
    assert failure_analysis.attribute_failure(case, item, meta_by_id=meta, filters={})[0] == "ranked_low"
    item["diagnostics"] = {"candidate_count": 2, "candidates": {}}
    assert failure_analysis.attribute_failure(case, item, meta_by_id=meta, filters={})[0] == "not_in_candidate_pool"
    assert failure_analysis.attribute_failure(case, item, meta_by_id={}, filters={})[0] == "bad_label"
    assert (
        failure_analysis.attribute_failure(case, item, meta_by_id=meta, filters={"media_type": "audio"})[0]
        == "excluded_by_filter"
    )
    inactive = _query("q2", must_hit=("a2",), should_hit=())
    assert (
        failure_analysis.attribute_failure(
            inactive, _row(inactive, ["x"]), meta_by_id=meta, filters={"status": "inactive"}
        )[0]
        == "inactive_asset"
    )

    neg = _query("n1", difficulty="negative", must_hit=(), should_hit=(), zero_hit=True)
    assert (
        failure_analysis.attribute_failure(neg, _row(neg, ["x"], 1), meta_by_id=meta, filters={})[0]
        == "negative_false_positive"
    )
    assert failure_analysis.attribute_failure(neg, _row(neg, [], 0), meta_by_id=meta, filters={}) == (None, None)
    must_not = _query("q3", must_not=("x",))
    assert (
        failure_analysis.attribute_failure(must_not, _row(must_not, ["a1", "x"]), meta_by_id=meta, filters={})[0]
        == "must_not_violation"
    )
    outside = _query("q4", must_hit=("a1",), should_hit=())
    assert (
        failure_analysis.attribute_failure(
            outside, _row(outside, ["x", "y", "z", "w", "v", "a1"]), meta_by_id=meta, filters={}
        )[0]
        == "ranked_outside_top5"
    )

    snapshot = failure_analysis.build_snapshot_map(
        [{"case": {"case_id": "q1"}, "result": {"top": [{"asset_id": "a1"}, {"asset_id": "x"}]}}], {"a1": "ref-a1"}
    )
    assert snapshot == {"q1": ["ref-a1", "x"]}
    diff = failure_analysis.compare_snapshot({"q1": ["a1"], "q9": ["a9"]}, {"q1": ["a2"], "q2": ["a2"]})
    assert diff["changed"] == ["q1"] and diff["removed"] == ["q9"] and diff["added"] == ["q2"]
    assert failure_analysis.summarize_failures(
        [{"attribution": "gate_rejected"}, {"attribution": "gate_rejected"}, {}]
    ) == {
        "gate_rejected": 2,
        "unknown": 1,
    }


def test_confirmed_gate_failures_only_confirmed_and_min_group() -> None:
    easy = [_query(f"q{i}", difficulty="easy", query=f"橘猫{i}") for i in range(5)]
    results = [_row(case, ["x"], total=1) for case in easy]
    failures, groups = gates.confirmed_gate_failures(results)
    assert groups["difficulty:easy"]["n"] == 5 and failures
    draft = [_query(f"d{i}", difficulty="easy", query=f"橘猫{i}", review_status="draft") for i in range(5)]
    draft_results = [_row(case, ["x"], total=1) for case in draft]
    assert gates.confirmed_gate_failures(draft_results)[0] == []
    assert gates.confirmed_gate_failures([])[0] == []


def test_report_markdown_baseline_and_summary(tmp_path: Path) -> None:
    case = _query("q1")
    rows = [_row(case, ["a1", "a2"])]
    groups = metrics.group_results(rows)
    json_rows = [
        {
            **rows[0],
            "case": {
                "case_id": "q1",
                "query": "窗台橘猫",
                "difficulty": "medium",
                "media": "image",
                "expected": {"must_hit": ["a1"]},
            },
        }
    ]
    failure = {
        "case": {
            "case_id": "q1",
            "query": "窗台橘猫",
            "difficulty": "medium",
            "media": "image",
            "expected": {"must_hit": ["a1"]},
        },
        "attribution": "gate_rejected",
        "failure_detail": "text_sim=0.300 < 0.480",
        "metrics": metrics.case_metrics(case, [], 0),
        "result": {"top": [{"asset_id": "a1", "media_type": "image", "ref": "ref-a1"}]},
    }
    payload = {
        "created_at": "2026-12-21T08:00:00+00:00",
        "mode": "fixture",
        "library_signature": "sig",
        "commit": "abc",
        "dataset": {"queries_file": "tests/eval/fixtures/queries.jsonl", "queries_sha256": "abc"},
        "models": {"text": "bge-small-zh-v1.5"},
        "library_assets": 31,
        "elapsed_seconds": 1.0,
        "groups": groups,
        "results": json_rows,
        "failures": [failure],
        "checks": {"warnings": ["w"], "errors": []},
        "verdict": {"label": "pass", "code": 0, "reasons": ["ok"]},
        "baseline": {
            "comparable": True,
            "note": "-",
            "deltas": [{"group": "positive", "metric": "mrr_at_10", "baseline": 1.0, "current": 0.9, "delta": -0.1}],
        },
        "snapshot": {"enabled": True, "changed": [], "added": [], "removed": []},
        "filters": {"cases": 1, "leaks": []},
    }
    markdown = report.render_markdown(payload)
    assert "# Cubby 检索评测报告" in markdown and "gate_rejected" in markdown and "q1" in markdown
    assert "警告：w" in markdown and "ref-a1(image)" in markdown
    json_path, md_path = report.write_report_files(payload, tmp_path / "reports", prefix="eval")
    assert json_path.exists() and md_path.exists() and json_path.name.startswith("eval-")

    baseline = report.compact_baseline(payload)
    assert baseline["schema"] == "cubby-eval-baseline-1" and baseline["mode"] == "fixture"
    path = tmp_path / "baseline.json"
    report.save_baseline(payload, path)
    assert report.load_baseline(path)["dataset_sha256"] == "abc"
    path.write_text('{"groups": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="基线文件格式不正确"):
        report.load_baseline(path)
    assert report.safe_timestamp("bad") and report.safe_timestamp()
    lines = report.summary_lines(payload)
    assert any("Hit@5" in line for line in lines)
    assert report._fmt(None) == "-" and report._fmt(1.23456) == "1.2346"
    empty_md = report.render_markdown({"groups": {}, "failures": [], "filters": {"cases": 0, "leaks": []}})
    assert "未配置基线" in empty_md and "未启用快照对比" in empty_md and "无失败用例" in empty_md


def test_real_eval_workdir_copies_vocabulary(tmp_path: Path) -> None:
    import sqlite3

    from scripts.eval_kit.runner import EvalOptions, _prepare_workdir

    library_home = tmp_path / "library"
    (library_home / "data").mkdir(parents=True)
    (library_home / "config").mkdir(parents=True)
    source_db = library_home / "data" / "library.db"
    # WAL 模式提交后不 checkpoint、保持源连接打开：数据只在 -wal 文件中，普通文件复制会丢失该行。
    source_conn = sqlite3.connect(source_db)
    source_conn.execute("PRAGMA journal_mode=WAL")
    source_conn.execute("CREATE TABLE probe (v TEXT)")
    source_conn.execute("INSERT INTO probe VALUES ('wal-row')")
    source_conn.commit()
    vocabulary = {"version": 3, "groups": [], "aliases": {"白兔": "兔子"}, "forbidden": []}
    (library_home / "config" / "vocabulary.json").write_text(__import__("json").dumps(vocabulary), encoding="utf-8")
    options = EvalOptions(
        mode="real",
        models_from=tmp_path,
        queries_path=tmp_path / "queries.jsonl",
        library_home=library_home,
    )
    temp, home = _prepare_workdir(options)
    try:
        snapshot_conn = sqlite3.connect(home / "data" / "library.db")
        try:
            assert snapshot_conn.execute("SELECT v FROM probe").fetchall() == [("wal-row",)]
        finally:
            snapshot_conn.close()
        assert __import__("json").loads((home / "config" / "vocabulary.json").read_text(encoding="utf-8")) == vocabulary
    finally:
        temp.cleanup()
        source_conn.close()
