"""评测体系专项测试：打标评测、校准与失败回流、真实集派生、运行器辅助与 CLI。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from scripts import build_eval_set, calibrate_retrieval, eval_tagging
from scripts.eval_kit import metrics, report, runner, tagging
from scripts.eval_kit.dataset import DatasetError, TaggingCase, read_jsonl

ROOT = Path(__file__).resolve().parents[2]


def _tag_case(review_status: str = "confirmed", **gold_overrides: Any) -> TaggingCase:
    gold: dict[str, Any] = {
        "category": "photo",
        "tags": ["橘猫", {"name": "窗台", "aliases": ["窗台边"]}],
        "attributes_required": {"主体": "猫"},
        "caption_required": ["橘猫"],
        "description_required": ["午睡"],
        "transcript_required": [],
        "forbidden_terms": ["雪山"],
    }
    gold.update(gold_overrides)
    return TaggingCase(
        case_id="t1",
        asset_ref="ref-1",
        media_type="image",
        review_status=review_status,
        source="manual",
        gold=gold,
    )


def _actual(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "case_id": "t1",
        "asset_ref": "ref-1",
        "category": "photo",
        "tags": ["窗台边", "橘猫"],
        "attributes": {"主体": "橘猫"},
        "caption": "窗台上的橘猫",
        "description": "午后静静午睡",
        "transcript": "",
        "extra_keywords": [],
    }
    base.update(overrides)
    return base


def test_tagging_case_matching_aliases_extras_and_failures() -> None:
    passed = tagging.evaluate_tagging_case(_tag_case(), _actual())
    assert passed["passed"] is True and passed["tag_precision"] == 1.0 and passed["tag_recall"] == 1.0
    assert passed["attribute_recall"] == 1.0 and passed["category_ok"] is True

    failed = tagging.evaluate_tagging_case(
        _tag_case(forbidden_tags=["雪山"]),
        _actual(tags=["橘猫", "多余", "雪山"], category="bgm", attributes={}, caption="风景", description="雪山风景"),
    )
    assert failed["passed"] is False
    assert failed["missing_tags"] == ["窗台"]
    assert failed["forbidden_tags"] == ["雪山"]
    assert failed["extra_tags"]
    assert failed["category_ok"] is False and failed["attribute_missing"]
    assert failed["caption_ok"] is False and failed["description_ok"] is False
    assert failed["forbidden_violations"] == ["雪山"]


def test_evaluate_tagging_handles_missing_actual_and_gate_only_confirmed() -> None:
    confirmed = _tag_case("confirmed")
    draft = _tag_case("draft")
    draft = TaggingCase("t2", "ref-2", "audio", "draft", "manual", draft.gold)
    report_data = tagging.evaluate_tagging([confirmed, draft], [_actual()])
    assert report_data["summary"]["confirmed"] == 1 and report_data["summary"]["draft"] == 1
    assert report_data["summary"]["missing_actual"] == ["t2"]
    assert report_data["confirmed"]["passed_rate"] == 1.0
    assert report_data["draft"]["actual_found_rate"] == 0.0
    assert report_data["groups"]["media:audio"]["n"] == 1
    assert tagging.tagging_gate_failures(report_data) == []

    bad_actual = _actual(
        tags=["其他"], category="x", attributes={}, caption="", description="", extra_keywords=["雪山"]
    )
    bad = tagging.evaluate_tagging([confirmed], [bad_actual])
    failures = tagging.tagging_gate_failures(bad)
    assert any("tag_recall" in item for item in failures)
    assert any("必填缺失" in item for item in failures)
    assert any("禁用词" in item for item in failures)
    draft_only = tagging.evaluate_tagging([draft], [])
    assert tagging.tagging_gate_failures(draft_only) == []

    markdown = tagging.render_tagging_markdown(bad, verdict={"label": "fail", "code": 1})
    assert "# Cubby 打标质量评测报告" in markdown and "t1" in markdown and "缺标签" in markdown
    ok_markdown = tagging.render_tagging_markdown(report_data, verdict={"label": "warnings", "code": 0})
    assert "t2" in ok_markdown


def test_tagging_cli_fixture_runs_and_writes_reports(tmp_path: Path) -> None:
    code = eval_tagging.main(["--mode", "fixture", "--report-dir", str(tmp_path), "--json"])
    assert code == 0
    files = sorted(tmp_path.iterdir())
    assert any(path.name.startswith("tagging-") and path.suffix == ".json" for path in files)
    assert any(path.name.startswith("tagging-") and path.suffix == ".md" for path in files)
    assert eval_tagging.main(["--mode", "real", "--library-home", str(tmp_path / "missing")]) == 2
    assert eval_tagging.main(["--mode", "fixture", "--cases", str(tmp_path / "none.jsonl")]) == 2


def _combo(**overrides: Any) -> calibrate_retrieval.Combo:
    weights = dict(calibrate_retrieval.RERANK_WEIGHTS)
    base: dict[str, Any] = {
        "text_floor": 0.48,
        "visual_floor": 0.43,
        "lexical_floor": 0.5,
        "visual_gain": 1.5,
        "weights": weights,
        "name": "test",
    }
    base.update(overrides)
    return calibrate_retrieval.Combo(**base)


def _candidate(asset_id: str, **overrides: Any) -> dict[str, Any]:
    gate = {
        "field_exact": 0.0,
        "tag_route_hit": False,
        "tag_coverage": 0.0,
        "fulltext_route_hit": False,
        "fulltext_coverage": 0.0,
        "text_sim": 0.45,
        "visual_sim": 0.2,
    }
    gate.update(overrides.pop("gate", {}))
    features = {
        "values": {
            "tag_coverage": 0.0,
            "text_sim": 0.45,
            "visual_sim": 0.2,
            "bm25_norm": 0.0,
            "field_exact": 0.0,
            "quality": 0.5,
            "freshness": 0.5,
            "usage": 0.0,
        },
        "lines": {},
    }
    features.update(overrides.pop("features", {}))
    return {"asset_id": asset_id, "created_at": "2026-12-20T00:00:00Z", "gate": gate, "features": features, **overrides}


def _report_fixture() -> dict[str, Any]:
    positive_case = {
        "case_id": "q1",
        "query": "窗台橘猫",
        "difficulty": "easy",
        "media": "image",
        "review_status": "confirmed",
        "expected": {"must_hit": ["a1"]},
    }
    negative_case = {
        "case_id": "n1",
        "query": "鲸鱼",
        "difficulty": "negative",
        "media": "mixed",
        "review_status": "confirmed",
        "expected": {"zero_hit": True},
    }
    return {
        "mode": "fixture",
        "config_snapshot": {
            "default_text_relevance_floor": 0.48,
            "default_visual_relevance_floor": 0.43,
            "lexical_coverage_floor": 0.5,
            "visual_semantic_gains": {"chinese-clip-vit-b16": 1.5},
            "rerank_weights": dict(calibrate_retrieval.RERANK_WEIGHTS),
        },
        "results": [
            {
                "case": positive_case,
                "elapsed_ms": 5.0,
                "diagnostics": {
                    "candidates": {
                        "a1": _candidate("a1"),
                        "a2": _candidate("a2", gate={"text_sim": 0.3, "visual_sim": 0.1}),
                    }
                },
            },
            {
                "case": negative_case,
                "elapsed_ms": 5.0,
                "diagnostics": {"candidates": {"a3": _candidate("a3")}},
            },
        ],
        "failures": [
            {"case": {**positive_case, "expected": {"must_hit": ["a1"]}}},
            {"case": {**positive_case}},
        ],
    }


def test_calibration_helpers_and_export_failures(tmp_path: Path) -> None:
    current = calibrate_retrieval._current_settings({})
    assert current["text_floor"] == 0.51 and current["visual_floor"] == 0.44
    model_report = {
        "models": {"text": {"name": "my-text"}, "image": {"name": "my-image"}},
        "config_snapshot": {
            "text_relevance_floors": {"my-text": 0.77},
            "visual_relevance_floors": {"my-image": 0.66},
            "visual_semantic_gains": {"my-image": 2.0},
            "default_text_relevance_floor": 0.1,
            "default_visual_relevance_floor": 0.2,
        },
    }
    resolved = calibrate_retrieval._current_settings(model_report)
    assert resolved["text_floor"] == 0.77 and resolved["visual_floor"] == 0.66 and resolved["visual_gain"] == 2.0
    inferred = calibrate_retrieval._current_settings(
        {"config_snapshot": {"text_relevance_floors": {"only-model": 0.73}, "visual_semantic_gains": {}}}
    )
    assert inferred["text_floor"] == 0.73 and inferred["visual_gain"] == 1.0
    assert calibrate_retrieval._parse_floats("0.5, 0.4,0.5,", [0.1]) == [0.4, 0.5]
    assert calibrate_retrieval._parse_floats("", [0.2]) == [0.2]

    low = _combo(text_floor=0.4)
    high = _combo(text_floor=0.48)
    candidate = _candidate("a1")
    assert calibrate_retrieval._admitted_with(candidate["gate"], low) is True
    assert calibrate_retrieval._admitted_with(candidate["gate"], high) is False
    assert calibrate_retrieval._admitted_with(None, low) is False
    tag_gate = {**candidate["gate"], "tag_route_hit": True, "tag_coverage": 1.0, "text_sim": 0.0}
    assert calibrate_retrieval._admitted_with(tag_gate, high) is True
    audio_gate = {**candidate["gate"], "text_sim": 0.5}
    audio_combo = _combo(text_floor=0.4, audio_text_floor=0.55)
    assert calibrate_retrieval._admitted_with(audio_gate, audio_combo, media_type="audio") is False
    assert calibrate_retrieval._admitted_with(audio_gate, audio_combo, media_type="image") is True
    assert calibrate_retrieval._admitted_with(audio_gate, low, media_type="audio") is True
    assert calibrate_retrieval._score_candidate(candidate, low) > 0

    temp_missing = _candidate(
        "a4",
        features={
            "values": {**candidate["features"]["values"], "text_sim": None, "visual_sim": None},
            "lines": {"semantic_sim": {"status": "temporary_missing"}},
        },
    )
    assert calibrate_retrieval._score_candidate(temp_missing, low) > 0
    with pytest.raises(ValueError, match="缺少重排特征"):
        calibrate_retrieval._score_candidate({"asset_id": "x"}, low)

    weights_file = tmp_path / "weights.json"
    weights_file.write_text(json.dumps([{"name": "more_sem", "weights": {"semantic_sim": 0.6}}]), encoding="utf-8")
    presets = calibrate_retrieval._weight_presets(str(weights_file), current["weights"])
    assert [name for name, _ in presets] == ["current", "more_sem"]
    with pytest.raises(ValueError, match="无法读取文件"):
        calibrate_retrieval._weight_presets(str(tmp_path / "none.json"), current["weights"])
    weights_file.write_text(json.dumps([{"name": "bad"}]), encoding="utf-8")
    with pytest.raises(ValueError, match="缺少 weights"):
        calibrate_retrieval._weight_presets(str(weights_file), current["weights"])
    weights_file.write_text(
        json.dumps([{"name": "zero", "weights": {k: 0 for k in current["weights"]}}]), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="权重和"):
        calibrate_retrieval._weight_presets(str(weights_file), current["weights"])

    data = _report_fixture()
    entry = data["results"][0]
    sim_low = calibrate_retrieval._simulate_item(entry, low)
    assert sim_low["metrics"]["hit_rate_at_5"] == 1.0
    sim_high = calibrate_retrieval._simulate_item(entry, high)
    assert sim_high["metrics"]["hit_rate_at_5"] == 0.0
    evaluated = calibrate_retrieval._evaluate_combo(data["results"], low)
    assert "n1" in evaluated["failed_cases"]
    negative_template = data["results"][1]
    negatives = [
        {
            **negative_template,
            "case": {**negative_template["case"], "case_id": f"n{i}"},
        }
        for i in range(5)
    ]
    gated = calibrate_retrieval._evaluate_combo(negatives, low)
    assert gated["gate_pass"] is False and any("negative_pass_rate" in item for item in gated["gate_failures"])

    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    out_path = tmp_path / "reflow.jsonl"
    assert (
        calibrate_retrieval.main(["--report", str(report_path), "--export-only", "--export-failures", str(out_path)])
        == 0
    )
    rows = read_jsonl(out_path)
    assert len(rows) == 1 and rows[0]["case_id"] == "q1_reflow" and rows[0]["review_status"] == "draft"
    out_json = tmp_path / "calibration.json"
    assert (
        calibrate_retrieval.main(
            [
                "--report",
                str(report_path),
                "--text-floors",
                "0.40,0.48",
                "--visual-floors",
                "0.43",
                "--lexical-floors",
                "0.5",
                "--visual-gains",
                "1.5",
                "--top",
                "2",
                "--out",
                str(out_json),
            ]
        )
        == 0
    )
    assert json.loads(out_json.read_text(encoding="utf-8"))["combos_tested"] == 2

    real_report = tmp_path / "real.json"
    real_report.write_text(json.dumps({"mode": "real"}), encoding="utf-8")
    assert calibrate_retrieval.main(["--report", str(real_report)]) == 2
    inside = ROOT / "should-not-exist-reflow.jsonl"
    with pytest.raises(ValueError, match="不得导出到仓库"):
        calibrate_retrieval._export_failure_cases({"mode": "real", "failures": []}, inside)
    assert not inside.exists()


def _metadata() -> dict[str, dict[str, Any]]:
    return {
        "a1": {
            "media_type": "audio",
            "category": "bgm",
            "status": "active",
            "tags": ["治愈", "清晨"],
            "attributes": {},
            "technical": {"duration": 40.0},
            "caption": "清晨",
            "description": "",
            "extra_keywords": [],
            "transcript": "",
        },
        "a2": {
            "media_type": "audio",
            "category": "sfx",
            "status": "active",
            "tags": ["自然"],
            "attributes": {},
            "technical": {"duration": 10.0},
            "caption": "海浪",
            "description": "",
            "extra_keywords": [],
            "transcript": "",
        },
        "a3": {
            "media_type": "video",
            "category": "clip",
            "status": "active",
            "tags": ["城市"],
            "attributes": {},
            "technical": {"duration": 20.0},
            "caption": "城市",
            "description": "",
            "extra_keywords": [],
            "transcript": "",
        },
        "a4": {
            "media_type": "image",
            "category": "photo",
            "status": "active",
            "tags": ["治愈"],
            "attributes": {},
            "caption": "图",
            "description": "",
            "extra_keywords": [],
            "transcript": "",
        },
        "a5": {"media_type": "image", "category": "photo", "status": "inactive", "tags": [], "attributes": {}},
    }


def test_build_eval_set_derivations_and_repo_guard(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="不得写入仓库"):
        build_eval_set.ensure_outside_repo(ROOT / "eval_out")
    assert build_eval_set.ensure_outside_repo(tmp_path) == tmp_path.resolve()

    metadata = _metadata()
    cases = build_eval_set.build_filter_cases(metadata, [{"query": "适合城市旅游vlog的视频素材"}])
    ids = {item["case_id"] for item in cases}
    assert {"f_media_audio", "f_audio_bgm", "f_audio_duration_min", "f_query_audio", "f_query_video"} <= ids
    assert any(case_id.startswith("f_tag_") for case_id in ids)
    assert any(case_id.startswith("f_exclude_") for case_id in ids)
    assert all(item["review_status"] == "draft" for item in cases)
    query_case = next(item for item in cases if item["case_id"] == "f_query_video")
    assert query_case["query"] == "适合城市旅游vlog的视频素材" and query_case["source"] == "usage"

    tagging_cases = build_eval_set.build_tagging_cases(metadata)
    assert [item["asset_ref"] for item in tagging_cases] == ["a1", "a2", "a3", "a4"]
    assert all(item["review_status"] == "draft" for item in tagging_cases)
    assert all(item["gold"]["derived_from"] == "current_metadata" for item in tagging_cases)

    db = tmp_path / "library.db"
    connection = sqlite3.connect(db)
    connection.execute("CREATE TABLE usage_events (event_type TEXT, query TEXT, ts TEXT)")
    connection.executemany(
        "INSERT INTO usage_events VALUES (?, ?, ?)",
        [
            ("search", "橘猫", "2026-12-20"),
            ("search", "橘猫", "2026-12-21"),
            ("search", "", "x"),
            ("open", "橘猫", "x"),
        ],
    )
    connection.commit()
    connection.close()
    usage = build_eval_set.export_usage_queries(db, 10)
    assert usage == [{"query": "橘猫", "count": 2, "last_ts": "2026-12-21"}]
    empty_db = tmp_path / "empty.db"
    sqlite3.connect(empty_db).close()
    assert build_eval_set.export_usage_queries(empty_db, 10) == []

    assert build_eval_set.main(["--library-home", str(tmp_path / "missing"), "--out-dir", str(tmp_path / "out")]) == 2
    assert build_eval_set.main(["--library-home", str(tmp_path), "--out-dir", str(ROOT / "bad-out")]) == 2


def test_runner_baseline_snapshot_diagnostics_and_gates(tmp_path: Path) -> None:
    options = runner.EvalOptions(
        mode="fixture",
        models_from=tmp_path / "models",
        queries_path=tmp_path / "queries.jsonl",
        baseline_path=tmp_path / "baseline.json",
        snapshot_path=tmp_path / "snapshot.json",
        threshold=0.05,
    )
    groups = {
        "difficulty:easy": {"n": 6, "hit_rate_at_5": 0.8, "recall_at_10": 1.0, "mrr_at_10": 1.0, "ndcg_at_10": 1.0}
    }
    report.save_baseline(
        {
            "created_at": "2026-12-21",
            "mode": "fixture",
            "dataset": {"queries_sha256": "abc"},
            "groups": {**groups, "difficulty:easy": {**groups["difficulty:easy"], "hit_rate_at_5": 1.0}},
        },
        options.baseline_path,
    )
    baseline, reasons = runner._evaluate_baseline(groups, options, "abc", "fixture")
    assert baseline and baseline["comparable"] is True and reasons
    incompatible, reasons = runner._evaluate_baseline(groups, options, "other", "fixture")
    assert incompatible and incompatible["comparable"] is False and reasons == []

    update_options = runner.EvalOptions(
        mode="fixture",
        models_from=tmp_path / "models",
        queries_path=tmp_path / "queries.jsonl",
        baseline_path=tmp_path / "baseline.json",
        snapshot_path=tmp_path / "snapshot.json",
        update_snapshot=True,
        threshold=0.05,
    )
    snap, reasons, warnings = runner._evaluate_snapshot({"q1": ["a1"]}, update_options, "abc", "fixture")
    assert snap["updated"] is True and reasons == [] and warnings == []
    snap, reasons, warnings = runner._evaluate_snapshot({"q1": ["a1"]}, options, "abc", "fixture")
    assert snap["changed"] == [] and not reasons and not warnings
    snap, reasons, warnings = runner._evaluate_snapshot({"q1": ["a2"], "q2": ["b1"]}, options, "abc", "fixture")
    # D-097：Top10 快照变化只写 warnings 作报告，不再产生阻断 reasons。
    assert not reasons and warnings and snap["changed"] == ["q1"]
    snap, reasons, warnings = runner._evaluate_snapshot({"q1": ["a1"]}, options, "abc", "fixture")
    options_missing = runner.EvalOptions(
        mode="fixture",
        models_from=tmp_path / "models",
        queries_path=tmp_path / "queries.jsonl",
        snapshot_path=tmp_path / "absent.json",
    )
    snap, reasons, warnings = runner._evaluate_snapshot({"q1": ["a1"]}, options_missing, "abc", "fixture")
    assert snap and snap["updated"] is False and warnings and not reasons
    options_none = runner.EvalOptions(
        mode="fixture", models_from=tmp_path / "models", queries_path=tmp_path / "q.jsonl"
    )
    assert runner._evaluate_snapshot({}, options_none, "abc", "fixture") == (None, [], [])
    assert runner._evaluate_baseline(groups, options_none, "abc", "fixture") == (None, [])

    normalized = runner._normalize_diagnostics(
        {"query": "猫", "candidate_count": 1, "candidates": {"id1": {"gate": {}, "final_rank": 1}}}, {"id1": "ref1"}
    )
    assert normalized["candidates"]["ref1"]["asset_id"] == "ref1"

    checks = {"warnings": [], "errors": []}
    case = {"case_id": "q1", "difficulty": "easy", "media": "image", "review_status": "confirmed", "query": "猫"}
    results = [
        {
            "case": case,
            "result": {"top": [{"asset_id": "bad"}], "total": 1},
            "metrics": metrics.case_metrics(
                type(
                    "C",
                    (),
                    {
                        "difficulty": "easy",
                        "must_hit": ("a1",),
                        "should_hit": (),
                        "must_not": ("bad",),
                        "zero_hit": False,
                    },
                )(),
                ["bad"],
                1,
            ),
            "elapsed_ms": 1.0,
        }
    ]
    reasons = runner._collect_gate_reasons(results, {"leaks": [{"case_id": "f1"}]}, checks)
    assert any("过滤合规泄漏" in reason for reason in reasons)
    assert any("must_not" in reason for reason in reasons)
    draft_results = [{**results[0], "case": {**case, "review_status": "draft"}}]
    runner._collect_gate_reasons(draft_results, None, checks)
    assert checks["warnings"] and "draft" in checks["warnings"][0]
