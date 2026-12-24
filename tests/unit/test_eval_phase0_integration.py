"""D-097 Phase 0 测试（二）：临时 SQLite + 假编码器验证向量保障、过滤、打标防自比与 B0 构建。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from cubby_library.auth.principal import host_principal
from cubby_library.embedding.provider import EncoderSet
from cubby_library.interfaces.context import AppContext, build_context
from cubby_library.storage.db import connect, migrate, transaction
from cubby_library.storage.objects import ObjectStore
from cubby_library.storage.usage import record_usage
from scripts import build_b0_eval, build_eval_set, eval_tagging
from scripts.eval_kit import runner
from scripts.eval_kit.dataset import (
    DatasetError,
    FilterCase,
    QueryCase,
    load_filter_cases,
    read_jsonl,
    write_jsonl,
)
from scripts.eval_kit.fixture_data import render_image_png
from scripts.eval_kit.library_ops import (
    count_hard_filtered_assets,
    ensure_selected_vectors_ready,
    export_tagging_actual,
    insert_fixture_assets,
    library_signature,
    read_library_metadata,
)
from scripts.eval_kit.runner import EvalOptions
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder


def _make_ctx(home: Path, *, vector_mode: str = "on") -> AppContext:
    (home / "config").mkdir(parents=True, exist_ok=True)
    (home / "data").mkdir(parents=True, exist_ok=True)
    (home / "config" / "cubby.json").write_text(
        json.dumps({"server": {"open_browser": False}, "vector": {"mode": vector_mode}}), encoding="utf-8"
    )
    return build_context(
        home,
        encoders=EncoderSet(text=FakeTextEncoder(), image=FakeImageEncoder()),
        start_worker=False,
        start_maintenance=False,
    )


@pytest.fixture()
def fake_ctx(tmp_path: Path) -> Any:
    ctx = _make_ctx(tmp_path / "home")
    try:
        insert_fixture_assets(ctx, ObjectStore(ctx.objects_root), host_principal())
        ensure_selected_vectors_ready(ctx, source_objects_root=ctx.objects_root)
        yield ctx
    finally:
        ctx.close()


def test_ensure_vectors_ready_freshness_and_coverage_failure(
    fake_ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = ensure_selected_vectors_ready(fake_ctx, source_objects_root=fake_ctx.objects_root)
    assert summary["text_coverage"] == 1.0 and summary["visual_coverage"] == 1.0

    # 跳过补算并删除 2 行文本向量后，覆盖率不足 0.995 必须显式报错，拒绝纯词法冒充语义评测。
    conn = sqlite3.connect(fake_ctx.db_path)
    ids = [r[0] for r in conn.execute("SELECT asset_id FROM assets LIMIT 2").fetchall()]
    conn.executemany("DELETE FROM asset_embeddings WHERE asset_id=? AND modality='text'", [(i,) for i in ids])
    conn.commit()
    conn.close()
    monkeypatch.setattr("scripts.eval_kit.library_ops._sync_missing_vectors", lambda ctx, root: None)
    with pytest.raises(RuntimeError, match="拒绝在向量未就绪时按纯词法冒充语义评测"):
        ensure_selected_vectors_ready(fake_ctx, min_coverage=0.995)


def test_count_hard_filtered_assets_matches_sql(fake_ctx: AppContext) -> None:
    assert count_hard_filtered_assets(fake_ctx.db_path, {"media_type": "audio"}) == 5
    assert count_hard_filtered_assets(fake_ctx.db_path, {"status": "active"}) == 31
    assert count_hard_filtered_assets(fake_ctx.db_path, {"media_type": "image", "tags": ["橘猫"]}) >= 1


def test_runner_filter_dynamic_and_strict_modes(fake_ctx: AppContext) -> None:
    principal = host_principal()
    stale_case = FilterCase("f_stale", "", {"media_type": "video"}, {"expected_total": 99}, "confirmed", "manual")
    strict_case = FilterCase(
        "f_strict",
        "",
        {"media_type": "video"},
        {"expected_total": 99, "strict_expected_total": True},
        "confirmed",
        "manual",
    )
    query_case = FilterCase("f_q", "橘猫", {"media_type": "video"}, {"expected_total": 999}, "confirmed", "manual")
    warnings: list[str] = []
    report = runner._run_filters(
        fake_ctx, principal, [stale_case, strict_case, query_case], mode="real", warnings=warnings
    )
    assert report["cases"] == 3
    by_id = {r["case_id"]: r for r in report["results"]}
    assert by_id["f_stale"]["violations"] == [] and by_id["f_stale"]["expected_total_used"] == 4
    assert by_id["f_stale"]["frozen_expected_total"] == 99
    assert by_id["f_strict"]["violations"] and by_id["f_strict"]["violations"][0]["rule"] == "expected_total"
    assert by_id["f_q"]["violations"] == [] and by_id["f_q"]["expected_total_used"] is None
    assert any("f_stale" in w for w in warnings)


def test_stale_zero_hit_split_and_baseline_library_signature(fake_ctx: AppContext, tmp_path: Path) -> None:
    meta = read_library_metadata(fake_ctx.db_path)
    sig = library_signature(meta)
    stale_q = QueryCase(
        "n1", "鲸鱼", "negative", "mixed", "manual", "confirmed", {}, (), (), (), True, library_signature="old-sig"
    )
    same_q = QueryCase(
        "n2", "鲸鱼", "negative", "mixed", "manual", "confirmed", {}, (), (), (), True, library_signature=sig
    )
    assert runner._is_stale_zero_hit(stale_q, sig) is True
    assert runner._is_stale_zero_hit(same_q, sig) is False
    assert runner._is_stale_zero_hit(same_q.__class__(**{**same_q.__dict__, "library_signature": ""}), sig) is False

    options = EvalOptions(
        mode="real",
        models_from=tmp_path,
        queries_path=tmp_path / "q.jsonl",
        check_stability=False,
        verbose=False,
    )
    prepared = runner._Prepared(
        meta_by_id=meta,
        resolve=lambda r: r if r in meta else None,
        id_to_ref={},
        library_media_types={"image", "video", "audio"},
        library_signature=sig,
        library_assets=31,
        ready_vectors={},
        failed_vectors={},
    )
    cases = [
        stale_q,
        QueryCase("n_abs", "绝对不存在的词xyzabc", "negative", "mixed", "manual", "confirmed", {}, (), (), (), True),
    ]
    results, mismatches, stale_results = runner._run_queries(fake_ctx, host_principal(), cases, prepared, options)
    assert [r["case"]["case_id"] for r in stale_results] == ["n1"]
    assert [r["case"]["case_id"] for r in results] == ["n_abs"] and mismatches == []
    s = runner._stale_summary(stale_results)
    assert s["count"] == 1 and "cases" in s

    b_path = tmp_path / "b.json"
    b_path.write_text(
        json.dumps(
            {
                "mode": "fixture",
                "dataset_sha256": "abc",
                "library_signature": "sig_old",
                "groups": {"difficulty:easy": {"n": 6, "hit_rate_at_5": 1.0}},
            }
        ),
        encoding="utf-8",
    )
    opt = EvalOptions(mode="fixture", models_from=tmp_path, queries_path=tmp_path / "q.jsonl", baseline_path=b_path)
    base, reasons = runner._evaluate_baseline(
        {"difficulty:easy": {"n": 6, "hit_rate_at_5": 0.0}}, opt, "abc", "fixture", library_signature="sig_new"
    )
    assert base and base["comparable"] is False and base["regressions"] == [] and reasons == []


def _insert_real_metadata(home: Path) -> dict[str, dict[str, Any]]:
    ctx = _make_ctx(home, vector_mode="off")
    try:
        insert_fixture_assets(ctx, ObjectStore(ctx.objects_root), host_principal())
        return read_library_metadata(ctx.db_path)
    finally:
        ctx.close()


def test_eval_tagging_real_self_export_blocked_and_independent_accepted(tmp_path: Path) -> None:
    home = tmp_path / "real_home"
    metadata = _insert_real_metadata(home)

    assert eval_tagging.main(["--mode", "real"]) == 2
    assert eval_tagging.main(["--mode", "real", "--library-home", str(tmp_path / "missing")]) == 2

    out_quality = tmp_path / "quality_reports"
    code = eval_tagging.main(
        ["--mode", "real", "--library-home", str(home), "--report-dir", str(out_quality), "--json"]
    )
    assert code == 0
    quality_json = json.loads(next(out_quality.glob("tagging-*.json")).read_text(encoding="utf-8"))
    assert quality_json["mode_label"] == "metadata_quality" and quality_json["tag_f1"] is None
    assert "元数据完整度检查报告" in next(out_quality.glob("tagging-*.md")).read_text(encoding="utf-8")

    self_file = tmp_path / "self_actual.jsonl"
    write_jsonl(self_file, export_tagging_actual(metadata))
    assert eval_tagging.main(["--mode", "real", "--actual", str(self_file), "--library-home", str(home)]) == 2

    cases_path = tmp_path / "gold.jsonl"
    sample_ids = sorted(metadata)[:4]
    gold_rows = []
    actual_rows = []
    for idx, aid in enumerate(sample_ids):
        meta = metadata[aid]
        gold_rows.append(
            {
                "case_id": f"g{idx}",
                "asset_ref": aid,
                "media_type": meta["media_type"],
                "review_status": "confirmed",
                "source": "manual",
                "gold": {"category": meta["category"], "tags": list(meta["tags"])[:3]},
            }
        )
        actual_rows.append(
            {
                "case_id": f"g{idx}",
                "asset_id": aid,
                "category": meta["category"],
                "tags": list(meta["tags"])[:1],
                "attributes": {},
                "caption": "独立标注标题",
                "description": "独立标注描述",
                "extra_keywords": [],
                "transcript": meta["transcript"],
            }
        )
    write_jsonl(cases_path, gold_rows)
    ind_file = tmp_path / "ind_actual.jsonl"
    write_jsonl(ind_file, actual_rows)
    out_dir = tmp_path / "reports"
    code = eval_tagging.main(
        [
            "--mode",
            "real",
            "--cases",
            str(cases_path),
            "--actual",
            str(ind_file),
            "--library-home",
            str(home),
            "--report-dir",
            str(out_dir),
            "--json",
        ]
    )
    assert code == 1
    saved_data = json.loads(next(out_dir.glob("tagging-*.json")).read_text(encoding="utf-8"))
    assert saved_data["mode_label"] == "independent_comparison"
    assert saved_data["confirmed"]["tag_recall"] < 1.0

    from scripts.eval_kit.dataset import load_tagging_cases

    write_jsonl(
        tmp_path / "bad_gold.jsonl",
        [
            {
                "case_id": "bc",
                "gold": {"tags": ["猫"], "derived_from": "current_metadata"},
                "review_status": "confirmed",
            }
        ],
    )
    with pytest.raises(DatasetError, match="current_metadata"):
        load_tagging_cases(tmp_path / "bad_gold.jsonl")
    assert (
        eval_tagging.main(
            [
                "--mode",
                "real",
                "--cases",
                str(tmp_path / "bad_gold.jsonl"),
                "--actual",
                str(ind_file),
            ]
        )
        == 2
    )


def test_build_eval_set_ime_filter(tmp_path: Path) -> None:
    db = tmp_path / "usage.db"
    migrate(db)
    conn = connect(db)
    with transaction(conn):
        for q in ("橘猫", "lv'y", "桌子上you", "vlog"):
            record_usage(conn, "search", query=q, meta={"total": 0})
    conn.close()
    assert {r["query"] for r in build_eval_set.export_usage_queries(db, 10)} == {"橘猫", "vlog"}
    assert len(build_eval_set.export_usage_queries(db, 10, exclude_ime=False)) == 4


def test_build_b0_package_offline(tmp_path: Path) -> None:
    src_home = tmp_path / "src_home"
    ctx = _make_ctx(src_home)
    try:
        store = ObjectStore(ctx.objects_root)
        png = render_image_png("circle", (10, 20, 30))
        store.write_bytes("images/2026/12/000000000099.png", png)
        src_ctx_db = connect(ctx.db_path)
        try:
            with transaction(src_ctx_db):
                record_usage(src_ctx_db, "search", query="lv'y", meta={"total": 0})
                record_usage(src_ctx_db, "search", query="船", meta={"total": 0})
        finally:
            src_ctx_db.close()
        created = ctx.services.assets.create_asset(
            host_principal(),
            {
                "asset_key": "images/2026/12/000000000099.png",
                "media_type": "image",
                "category": "",
                "caption": "船影",
                "description": "江面上的船只缓缓驶过水面，黄昏时分波光粼粼，画面安静自然。",
                "tags": ["船"],
                "extra_keywords": [],
                "attributes": {},
                "transcript": "",
                "file_hash": hashlib.sha256(png).hexdigest(),
            },
        )
        aid = str(created["asset"]["asset_id"])
        db_conn = connect(ctx.db_path)
        try:
            with transaction(db_conn):
                row = db_conn.execute("SELECT technical_json FROM assets WHERE asset_id=?", (aid,)).fetchone()
                tech = json.loads(row[0] or "{}")
                tech["source_filename"] = "harbor_boat_2026_黄昏渔港灯火.png"
                db_conn.execute(
                    "UPDATE assets SET technical_json=? WHERE asset_id=?",
                    (json.dumps(tech, ensure_ascii=False), aid),
                )
        finally:
            db_conn.close()
    finally:
        ctx.close()

    out_dir = tmp_path / "b0_out"
    summary = build_b0_eval.build_b0_package(src_home, out_dir, skip_pooled_search=True)
    assert summary["usage_ime_filtered"] == 1 and summary["filename_queries"] == 1
    lit = read_jsonl(out_dir / "literal_slices.jsonl")
    assert any(row["query"] == "船" for row in lit)
    filters = load_filter_cases(out_dir / "filters.jsonl")
    assert filters and all("expected_total" not in f.expect for f in filters)

    from tests.unit.test_eval_kit_assets import ROOT

    assert build_b0_eval.main(["--library-home", str(src_home), "--out-dir", str(ROOT / "no_b0")]) == 2
    assert (
        build_b0_eval.main(
            [
                "--library-home",
                str(src_home),
                "--out-dir",
                str(out_dir / "b2"),
                "--models-from",
                str(tmp_path / "no_models"),
            ]
        )
        == 2
    )


def test_evaluate_baseline_per_case_bootstrap_and_calibrate_split(tmp_path: Path) -> None:
    import json

    from scripts import calibrate_retrieval

    base_map = {f"q{i}": {"hit_rate_at_5": 1.0, "recall_at_10": 1.0} for i in range(20)}
    b_path = tmp_path / "b.json"
    b_path.write_text(
        json.dumps(
            {
                "mode": "fixture",
                "dataset_sha256": "abc",
                "groups": {"positive": {"n": 20, "hit_rate_at_5": 1.0}},
                "per_case": base_map,
            }
        ),
        encoding="utf-8",
    )
    results = []
    for i in range(20):
        c = {"case_id": f"q{i}", "difficulty": "easy", "media": "image", "review_status": "confirmed", "query": f"q{i}"}
        results.append({"case": c, "metrics": {"hit_rate_at_5": 0.0, "recall_at_10": 0.0}, "elapsed_ms": 1.0})
    opt = EvalOptions(mode="fixture", models_from=tmp_path, queries_path=tmp_path / "q.jsonl", baseline_path=b_path)
    base, reasons = runner._evaluate_baseline(
        {"positive": {"n": 20, "hit_rate_at_5": 0.0}}, opt, "abc", "fixture", results=results
    )
    assert base and base["method"] == "paired_bootstrap" and base["comparable"] is True
    assert any("配对 bootstrap" in r for r in reasons)

    # calibrate CLI ≥20 条切分输出 train 与 validation
    cand = {
        "asset_id": "a1",
        "created_at": "2026-12-01",
        "gate": {
            "field_exact": 0.0,
            "tag_route_hit": True,
            "tag_coverage": 1.0,
            "fulltext_route_hit": False,
            "fulltext_coverage": 0.0,
            "text_sim": 0.6,
            "visual_sim": 0.1,
        },
        "features": {
            "values": {
                "tag_coverage": 1.0,
                "text_sim": 0.6,
                "visual_sim": 0.1,
                "bm25_norm": 0.0,
                "field_exact": 0.0,
                "quality": 1.0,
                "freshness": 1.0,
                "usage": 0.0,
            },
            "lines": {},
        },
    }
    cal_results = []
    for i in range(24):
        aid = f"a{i}"
        local_cand = {**cand, "asset_id": aid}
        cal_results.append(
            {
                "case": {
                    "case_id": f"q{i}",
                    "query": "橘猫",
                    "difficulty": "easy",
                    "media": "image",
                    "review_status": "confirmed",
                    "expected": {"must_hit": [aid]},
                },
                "elapsed_ms": 5.0,
                "diagnostics": {"candidates": {aid: local_cand}},
            }
        )
    report_path = tmp_path / "r.json"
    report_path.write_text(json.dumps({"mode": "fixture", "results": cal_results}), encoding="utf-8")
    out_path = tmp_path / "cal_out.json"
    code = calibrate_retrieval.main(
        [
            "--report",
            str(report_path),
            "--text-floors",
            "0.4",
            "--visual-floors",
            "0.4",
            "--lexical-floors",
            "0.5",
            "--visual-gains",
            "1.5",
            "--out",
            str(out_path),
        ]
    )
    assert code == 0
    out_data = json.loads(out_path.read_text(encoding="utf-8"))
    assert out_data["split"]["split_applied"] is True and out_data["validation"]
