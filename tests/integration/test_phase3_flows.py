"""Phase 3 集成测试：query_variants 单批编码、显式排除参数与传图 match_mode 两档（D-102）。"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image
from starlette.testclient import TestClient

from cubby_library.auth.principal import host_principal
from cubby_library.embedding.provider import EncoderSet, VectorStates
from cubby_library.errors import CubbyError
from cubby_library.retrieval import constants as retr_constants
from cubby_library.retrieval import ltr as ltr_mod
from cubby_library.retrieval.ltr import LTR_FEATURE_DIM, LtrParams
from cubby_library.validation import validate_schema
from tests.fake_encoders import FakeTextEncoder
from tests.helpers import (
    auth_headers,
    create_image,
    create_token,
    harness,
    image_bytes,
    make_home,
    tool_err,
    tool_ok,
    upload_object,
)

FloatArray = NDArray[np.float32]
_TEXT_MODEL = "bge-small-zh-v1.5"
_IMAGE_MODEL = "chinese-clip-vit-b16"


class _AngleTextEncoder:
    """按文本内容返回精确角度向量并记录每次 encode_texts 批次，用于隔离验证语义变体与单批编码。"""

    model_name = _TEXT_MODEL

    def __init__(self) -> None:
        self.batches: list[list[str]] = []

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        self.batches.append([str(t) for t in texts])
        rows = [self._vector(str(t)) for t in texts]
        return np.stack(rows, axis=0).astype(np.float32)

    @staticmethod
    def _vector(text: str) -> FloatArray:
        if text == "模糊口语":
            return _angle_vec(0.459)
        if text == "同义说法":
            return _angle_vec(0.766)
        if "柑橘汽水" in text:
            return np.array([1.0, 0.0, 0.0], dtype=np.float32)
        return np.array([0.0, -1.0, 0.0], dtype=np.float32)


def _angle_vec(cosine: float) -> FloatArray:
    rad = math.acos(cosine)
    return np.array([math.cos(rad), math.sin(rad), 0.0], dtype=np.float32)


class _OrthogonalImageEncoder:
    """图像向量固定在 Z 轴、文本向量在 Y 轴负向，使视觉语义路点积恒为 0，不干扰文本语义断言。"""

    model_name = _IMAGE_MODEL

    def __init__(self) -> None:
        self.text_batches: list[list[str]] = []

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        self.text_batches.append([str(t) for t in texts])
        return np.tile(np.array([[0.0, -1.0, 0.0]], dtype=np.float32), (len(texts), 1))

    def encode_images(self, images: Sequence[Image.Image]) -> FloatArray:
        return np.tile(np.array([[0.0, 0.0, 1.0]], dtype=np.float32), (len(images), 1))


class _SceneImageEncoder:
    """按纯色图主色返回固定方向单位向量，精确控制 0.85（过 0.83 不过 0.90）与 0.80（被 0.83 挡）分档。"""

    model_name = _IMAGE_MODEL
    _S85 = math.sqrt(1.0 - 0.85**2)
    _S80 = math.sqrt(1.0 - 0.80**2)

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        return np.tile(np.array([[1.0, 0.0, 0.0]], dtype=np.float32), (len(texts), 1))

    def encode_images(self, images: Sequence[Image.Image]) -> FloatArray:
        return np.stack([self._vector(img) for img in images], axis=0).astype(np.float32)

    @classmethod
    def _vector(cls, image: Image.Image) -> FloatArray:
        small = np.asarray(image.convert("RGB").resize((4, 4)), dtype=np.float32)
        r, g, b = (float(v) for v in small.mean(axis=(0, 1)))
        if r >= 210.0:
            return np.array([1.0, 0.0, 0.0], dtype=np.float32)
        if r >= 170.0:
            return np.array([0.85, cls._S85, 0.0], dtype=np.float32)
        if r >= 140.0:
            return np.array([0.80, cls._S80, 0.0], dtype=np.float32)
        if b >= 180.0:
            return np.array([0.0, 1.0, 0.0], dtype=np.float32)
        _ = g
        return np.array([0.0, 0.0, 1.0], dtype=np.float32)


def _patch_models_available(monkeypatch: pytest.MonkeyPatch) -> None:
    """fake 编码器已注入但不落盘模型目录；把模型可用标记对齐到编码器可用，避免 notes 混入误报。"""
    monkeypatch.setattr(VectorStates, "text_available", lambda self: True)
    monkeypatch.setattr(VectorStates, "image_available", lambda self: True)


def _post_image(main: TestClient, path: str, data: bytes) -> Any:
    return main.post(path, content=data, headers={"Content-Type": "image/png"})


def _read_db(db_path: Path, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_query_variants_single_batch_and_semantic_rescue(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    text_enc = _AngleTextEncoder()
    image_enc = _OrthogonalImageEncoder()
    encoders = EncoderSet(text=text_enc, image=image_enc)
    with harness(home, encoders=encoders, start_maintenance=False) as (ctx, main, files):
        target = create_image(
            main,
            files,
            data=image_bytes(color=(210, 120, 40)),
            caption="柑橘汽水海报",
            description="夏日清爽饮品平面宣传摄影，适合电商详情页主图与户外广告使用。",
            tags=["饮品", "海报"],
            extra_keywords=[],
            attributes={},
        )["asset"]
        create_image(
            main,
            files,
            data=image_bytes(color=(30, 40, 50)),
            caption="机械键盘特写",
            description="桌面机械键盘静物特写照片，适合数码评测文章配图使用。",
            tags=["外设", "键盘"],
            extra_keywords=[],
            attributes={},
        )
        assert ctx.services.vectors.wait_idle(10.0)
        aid = target["asset_id"]
        principal = host_principal()
        before, diag_before = ctx.services.search.search_with_diagnostics(principal, {"query": "模糊口语"})
        assert before["total"] == 0 and before["zero_hit"] is True
        assert diag_before["candidates"][aid]["gate"]["admitted"] is False
        assert diag_before["candidates"][aid]["gate"]["text_sim"] == pytest.approx(0.459, abs=1e-4)
        assert diag_before["query"] == "模糊口语" and diag_before["query_variants"] == []

        text_enc.batches.clear()
        image_enc.text_batches.clear()
        payload = {"query": "模糊口语", "query_variants": ["同义说法"]}
        after, diag_after = ctx.services.search.search_with_diagnostics(principal, payload)
        assert text_enc.batches == [["模糊口语", "同义说法"]]
        assert image_enc.text_batches == [["模糊口语", "同义说法"]]
        assert after["total"] == 1 and [item["asset_id"] for item in after["items"]] == [aid]
        item = after["items"][0]
        assert item["match_reason"]["text_sim"] == pytest.approx(0.766, abs=1e-4)
        assert "text" in item["match_reason"]["routes"]
        validate_schema("search_response.json", after)
        assert diag_after["query"] == "模糊口语" and diag_after["original_query"] == "模糊口语"
        assert diag_after["query_variants"] == ["同义说法"] and diag_after["alias_variants"] == []

        via_mcp = tool_ok(main, "search_assets", payload)
        assert [entry["asset_id"] for entry in via_mcp["items"]] == [aid]
        blocked = tool_ok(main, "search_assets", {**payload, "tags": ["不存在的标签"]})
        assert blocked["total"] == 0 and blocked["zero_hit_stage"] == "hard_filter_empty"
        narrowed = tool_ok(main, "search_assets", {**payload, "tags": ["饮品"]})
        assert narrowed["total"] == 1 and narrowed["items"][0]["asset_id"] == aid


def test_query_variants_keep_primary_coverage_and_explain_variant_hits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_models_available(monkeypatch)
    home = make_home(tmp_path)
    encoders = EncoderSet(text=_AngleTextEncoder(), image=_OrthogonalImageEncoder())
    with harness(home, encoders=encoders, start_maintenance=False) as (ctx, main, files):
        semantic = create_image(
            main,
            files,
            data=image_bytes(color=(210, 120, 40)),
            caption="柑橘汽水海报",
            description="夏日清爽饮品平面宣传摄影，适合电商详情页主图与户外广告使用。",
            tags=["饮品"],
            extra_keywords=[],
            attributes={},
        )["asset"]
        primary = create_image(
            main,
            files,
            data=image_bytes(color=(40, 120, 200)),
            caption="词项覆盖对照样本",
            description="用于验证主查询标签覆盖率不被变体平均稀释的测试素材。",
            tags=["模糊", "口语"],
            extra_keywords=[],
            attributes={},
        )["asset"]
        variant_hit = create_image(
            main,
            files,
            data=image_bytes(color=(90, 160, 60)),
            caption="另一组标签命中样本",
            description="用于验证补充变体命中标签后解释字段如实展示命中词的素材。",
            tags=["同义", "说法"],
            extra_keywords=[],
            attributes={},
        )["asset"]
        assert ctx.services.vectors.wait_idle(10.0)
        ids = [semantic["asset_id"], primary["asset_id"], variant_hit["asset_id"]]
        result, diag = ctx.services.search.search_with_diagnostics(
            host_principal(), {"query": "模糊口语", "query_variants": ["同义说法", "模糊口语"]}
        )
        validate_schema("search_response.json", result)
        assert result["total"] == 3 and {item["asset_id"] for item in result["items"]} == set(ids)
        p_entry = diag["candidates"][ids[1]]
        assert p_entry["gate"]["tag_coverage"] == 1.0
        assert p_entry["features"]["values"]["tag_coverage"] == 1.0
        v_entry = diag["candidates"][ids[2]]
        assert v_entry["gate"]["admitted"] is True and v_entry["gate"]["tag_coverage"] == 1.0
        v_item = next(item for item in result["items"] if item["asset_id"] == ids[2])
        assert {"同义", "说法"} & set(v_item["match_reason"]["tags"])

        base_only = tool_ok(main, "search_assets", {"query": "模糊口语"})
        dup_variant = tool_ok(main, "search_assets", {"query": "模糊口语", "query_variants": ["模糊口语", "模糊口语"]})
        assert dup_variant == base_only
        empty_item_err = tool_err(main, "search_assets", {"query": "模糊口语", "query_variants": [""]})
        assert empty_item_err["code"] == "INVALID_ARGUMENT" and empty_item_err["details"]["guide"] == "search"


def _seed_sound_library(main: Any, files: Any) -> dict[str, str]:
    a_voice = create_image(
        main,
        files,
        data=image_bytes(color=(200, 50, 50)),
        caption="温暖人声旁白短片",
        tags=["人声", "旁白", "短片"],
        extra_keywords=[],
    )["asset"]["asset_id"]
    a_bgm = create_image(
        main,
        files,
        data=image_bytes(color=(50, 180, 60)),
        caption="无人声背景音乐短片",
        tags=["背景音乐", "无人声", "短片"],
        extra_keywords=[],
    )["asset"]["asset_id"]
    a_mention = create_image(
        main,
        files,
        data=image_bytes(color=(50, 60, 210)),
        caption="底部人声提示字幕短片",
        tags=["字幕", "短片"],
        extra_keywords=[],
    )["asset"]["asset_id"]
    return {"voice": a_voice, "bgm": a_bgm, "mention": a_mention}


def test_exclude_terms_priority_prefix_and_weak_suppression(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_models_available(monkeypatch)
    home = make_home(tmp_path)
    with harness(home, start_maintenance=False) as (ctx, main, files):
        ids = _seed_sound_library(main, files)
        assert ctx.services.vectors.wait_idle(10.0)
        principal = host_principal()

        baseline = tool_ok(main, "search_assets", {"query": "短片"})
        assert baseline["total"] == 3
        excluded = tool_ok(main, "search_assets", {"query": "短片", "exclude_terms": ["人声"]})
        validate_schema("search_response.json", excluded)
        assert {item["asset_id"] for item in excluded["items"]} == {ids["bgm"], ids["mention"]}
        assert excluded["total"] == 2 and excluded["weak_items"] == []

        neg_blocked, neg_diag = ctx.services.search.search_with_diagnostics(
            principal, {"query": "人声旁白", "tags": ["人声"], "exclude_terms": ["旁白"]}
        )
        assert neg_blocked["total"] == 0 and neg_blocked["zero_hit"] is True
        assert neg_blocked["weak_items"] == [] and neg_blocked["stage_counts"]["hard_filter_pool"] == 1
        assert neg_blocked["zero_hit_stage"] == "admission_rejected"
        assert neg_diag["neg_terms"] == ["旁白"]
        assert neg_diag["candidates"][ids["voice"]]["gate"]["negated"] is True

        implicit_exempt, implicit_diag = ctx.services.search.search_with_diagnostics(
            principal, {"query": "无人声的旁白", "tags": ["人声"]}
        )
        assert implicit_exempt["total"] == 1
        assert [item["asset_id"] for item in implicit_exempt["items"]] == [ids["voice"]]
        assert implicit_diag["neg_terms"] == []

        explicit_wins, explicit_diag = ctx.services.search.search_with_diagnostics(
            principal,
            {"query": "无人声的旁白", "tags": ["人声"], "exclude_terms": ["人声", "人声"]},
        )
        assert explicit_wins["total"] == 0 and explicit_diag["neg_terms"] == ["人声"]
        assert explicit_diag["query"] == "无人声的旁白"

        no_filter_neg, no_filter_diag = ctx.services.search.search_with_diagnostics(
            principal, {"query": "无人声的旁白"}
        )
        assert no_filter_diag["neg_terms"] == ["人声"]
        assert no_filter_diag["candidates"][ids["voice"]]["gate"]["negated"] is True
        assert ids["voice"] not in {item["asset_id"] for item in no_filter_neg["items"]}

        empty_q = tool_ok(main, "search_assets", {"query": "", "exclude_terms": ["人声"], "query_variants": ["短片"]})
        assert empty_q["total"] == 3
        invalid = main.get("/api/assets", params={"q": "短片", "exclude_terms": ["人声"], "bogus": "1"})
        assert invalid.status_code == 400 and invalid.json()["error"]["details"]["guide"] == "search"


def test_exclude_asset_ids_scope_pagination_direct_and_rest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_models_available(monkeypatch)
    home = make_home(tmp_path)
    with harness(home, start_maintenance=False) as (ctx, main, files):
        ids = _seed_sound_library(main, files)
        assert ctx.services.vectors.wait_idle(10.0)
        principal = host_principal()
        target = ids["bgm"]

        base = tool_ok(main, "search_assets", {"query": "短片"})
        assert base["total"] == 3 and base["stage_counts"]["hard_filter_pool"] == 3
        out, diag = ctx.services.search.search_with_diagnostics(
            principal, {"query": "短片", "exclude_asset_ids": [target, target, "as_000000000000"]}
        )
        assert out["total"] == 2 and target not in {item["asset_id"] for item in out["items"]}
        assert out["stage_counts"]["hard_filter_pool"] == 2
        assert target not in diag["candidates"]

        listed_all = tool_ok(main, "search_assets", {"query": "", "sort": "created_at_asc", "limit": 10})
        ordered_ids = [item["asset_id"] for item in listed_all["items"]]
        remaining = [aid for aid in ordered_ids if aid != target]
        one_page = tool_ok(
            main, "search_assets", {"query": "", "sort": "created_at_asc", "limit": 10, "exclude_asset_ids": [target]}
        )
        p0 = tool_ok(
            main,
            "search_assets",
            {"query": "", "sort": "created_at_asc", "limit": 1, "offset": 0, "exclude_asset_ids": [target]},
        )
        p1 = tool_ok(
            main,
            "search_assets",
            {"query": "", "sort": "created_at_asc", "limit": 1, "offset": 1, "exclude_asset_ids": [target]},
        )
        assert one_page["total"] == 2
        assert [item["asset_id"] for item in one_page["items"]] == remaining
        assert [p0["items"][0]["asset_id"], p1["items"][0]["asset_id"]] == remaining
        assert p0["total"] == 2 and p1["total"] == 2 and one_page["limit"] == 10

        direct = tool_ok(main, "search_assets", {"query": target})
        assert direct["total"] == 1 and direct["items"][0]["asset_id"] == target
        direct_ex = tool_ok(main, "search_assets", {"query": target, "exclude_asset_ids": [target]})
        assert direct_ex["total"] == 0 and direct_ex["zero_hit_stage"] == "no_candidate"
        assert direct_ex["weak_items"] == [] and direct_ex["stage_counts"]["hard_filter_pool"] == 2
        assert direct_ex["stage_counts"]["fused"] == 0 and direct_ex["notes"] == []

        all_ex = tool_ok(main, "search_assets", {"query": "短片", "exclude_asset_ids": list(ids.values())})
        assert all_ex["total"] == 0 and all_ex["zero_hit_stage"] == "hard_filter_empty"
        assert all_ex["stage_counts"]["hard_filter_pool"] == 0 and all_ex["weak_items"] == []

        rest_ids = main.get("/api/assets", params={"q": "短片", "exclude_asset_ids": target})
        assert rest_ids.status_code == 200 and rest_ids.json()["total"] == 2
        rest_var = main.get("/api/assets?q=短片&query_variants=室内&query_variants=房间,室内")
        assert rest_var.status_code == 200 and rest_var.json()["total"] >= 0
        rest_ex_terms = main.get(
            "/api/assets", params=[("q", "短片"), ("exclude_terms", "人声,鸟鸣"), ("exclude_terms", "人声")]
        )
        assert rest_ex_terms.status_code == 200 and rest_ex_terms.json()["total"] == 2

        bad_id = main.get("/api/assets", params={"q": "短片", "exclude_asset_ids": "not-an-id"})
        assert bad_id.status_code == 400 and bad_id.json()["error"]["details"]["guide"] == "search"
        status_rows = _read_db(ctx.db_path, "SELECT asset_id, status FROM assets WHERE asset_id = ?", (target,))
        assert len(status_rows) == 1 and status_rows[0]["status"] == "active"


def test_exclusions_apply_under_ltr_ranker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = make_home(tmp_path)
    params = LtrParams(
        mean=(0.0,) * LTR_FEATURE_DIM,
        scale=(1.0,) * LTR_FEATURE_DIM,
        weights=(0.0,) * LTR_FEATURE_DIM,
        bias=10.0,
        tau=0.5,
    )
    monkeypatch.setattr(retr_constants, "DEFAULT_RANKER_MODE", "ltr")
    monkeypatch.setattr(ltr_mod, "load_ltr_params", lambda path=None: params)
    ltr_mod.clear_ltr_cache()
    try:
        with harness(home, start_maintenance=False) as (ctx, main, files):
            ids = _seed_sound_library(main, files)
            assert ctx.services.vectors.wait_idle(10.0)
            principal = host_principal()
            result, diag = ctx.services.search.search_with_diagnostics(
                principal,
                {"query": "短片", "exclude_terms": ["人声"], "exclude_asset_ids": [ids["bgm"]]},
            )
            assert diag["ranker"] == "ltr"
            assert [item["asset_id"] for item in result["items"]] == [ids["mention"]]
            all_blocked, weak_diag = ctx.services.search.search_with_diagnostics(
                principal, {"query": "人声旁白", "tags": ["人声"], "exclude_terms": ["人声"]}
            )
            assert all_blocked["total"] == 0 and all_blocked["weak_items"] == []
            assert weak_diag["ranker"] == "ltr"
    finally:
        ltr_mod.clear_ltr_cache()


def test_search_by_image_match_modes_pagination_and_filters(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    encoders = EncoderSet(text=FakeTextEncoder(), image=_SceneImageEncoder())
    raw = {
        "a": image_bytes(fmt="PNG", size=(32, 32), color=(220, 30, 30)),
        "b": image_bytes(fmt="PNG", size=(32, 32), color=(180, 80, 40)),
        "c": image_bytes(fmt="PNG", size=(32, 32), color=(150, 110, 40)),
        "d": image_bytes(fmt="PNG", size=(32, 32), color=(40, 60, 220)),
        "green": image_bytes(fmt="PNG", size=(32, 32), color=(20, 220, 20)),
    }
    with harness(home, encoders=encoders, start_maintenance=False) as (ctx, main, files):
        a = create_image(main, files, data=raw["a"], caption="正红方块素材", tags=["红系"], extra_keywords=[])["asset"]
        b = create_image(main, files, data=raw["b"], caption="暖橙方块素材", tags=["橙系"], extra_keywords=[])["asset"]
        create_image(main, files, data=raw["c"], caption="暗橙方块素材", tags=["橙系"], extra_keywords=[])
        create_image(main, files, data=raw["d"], caption="纯蓝方块素材", tags=["蓝系"], extra_keywords=[])
        assert ctx.services.vectors.wait_idle(10.0)
        aid, bid = a["asset_id"], b["asset_id"]

        default_res = _post_image(main, "/api/search/image", raw["a"])
        assert default_res.status_code == 200
        body = default_res.json()
        validate_schema("search_response.json", body)
        assert body["total"] == 2 and [item["asset_id"] for item in body["items"]] == [aid, bid]
        assert [item["match_reason"]["visual_sim"] for item in body["items"]] == [1.0, 0.85]
        assert body["weak_items"] == [] and body["zero_hit"] is False

        explicit = _post_image(main, "/api/search/image?match_mode=similar_scene", raw["a"])
        assert explicit.status_code == 200 and explicit.json() == body
        near = _post_image(main, "/api/search/image?match_mode=near_duplicate", raw["a"]).json()
        assert near["total"] == 1 and [item["asset_id"] for item in near["items"]] == [aid]

        p0 = _post_image(main, "/api/search/image?limit=1&offset=0", raw["a"]).json()
        p1 = _post_image(main, "/api/search/image?limit=1&offset=1", raw["a"]).json()
        assert p0["total"] == 2 and p1["total"] == 2
        assert [p0["items"][0]["asset_id"], p1["items"][0]["asset_id"]] == [aid, bid]

        filtered = _post_image(main, "/api/search/image?match_mode=similar_scene&tags=橙系", raw["a"]).json()
        assert filtered["total"] == 1 and filtered["items"][0]["asset_id"] == bid
        near_filtered = _post_image(main, "/api/search/image?match_mode=near_duplicate&tags=橙系", raw["a"]).json()
        assert near_filtered["total"] == 0 and "未找到画面相似" in near_filtered["hint"]

        miss_scene = _post_image(main, "/api/search/image", raw["green"]).json()
        miss_near = _post_image(main, "/api/search/image?match_mode=near_duplicate", raw["green"]).json()
        assert miss_scene["total"] == 0 and miss_scene["weak_items"] == [] and miss_scene["zero_hit"] is True
        assert "未找到画面相似或同场景" in miss_scene["hint"]
        assert "未找到画面相似" in miss_near["hint"] and miss_near["hint"] != miss_scene["hint"]

        read_token = create_token(main, "只读传图", "read")
        ro = main.post(
            "/api/search/image?match_mode=near_duplicate",
            content=raw["a"],
            headers={"Content-Type": "image/png", **auth_headers(read_token)},
        )
        assert ro.status_code == 200 and ro.json()["total"] == 1

        key = str(upload_object(files, main, "preview", "image/png", raw["a"])["object_key"])
        m_def = tool_ok(main, "search_by_image", {"image_key": key})
        assert m_def == body
        m_near = tool_ok(main, "search_by_image", {"image_key": key, "match_mode": "near_duplicate"})
        assert m_near["total"] == 1 and m_near["items"][0]["asset_id"] == aid

        rows = _read_db(
            ctx.db_path, "SELECT meta_json FROM usage_events WHERE event_type='search' ORDER BY id DESC LIMIT 1"
        )
        meta = json.loads(str(rows[0]["meta_json"]))
        assert set(meta.keys()) == {"mode", "total"} and meta["mode"] == "image"


def test_search_by_image_rejects_invalid_mode_and_text_expansion_params(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    encoders = EncoderSet(text=FakeTextEncoder(), image=_SceneImageEncoder())
    red_bytes = image_bytes(fmt="PNG", size=(32, 32), color=(220, 30, 30))
    with harness(home, encoders=encoders, start_maintenance=False) as (ctx, main, files):
        create_image(main, files, data=red_bytes, caption="红色素材", tags=["红系"], extra_keywords=[])
        assert ctx.services.vectors.wait_idle(10.0)
        key = str(upload_object(files, main, "preview", "image/png", red_bytes)["object_key"])

        bad_mode = _post_image(main, "/api/search/image?match_mode=bogus", b"not even an image")
        assert bad_mode.status_code == 400
        err = bad_mode.json()["error"]
        assert err["code"] == "INVALID_ARGUMENT" and err["details"]["guide"] == "search"
        assert err["details"]["errors"][0]["field"] == "match_mode"

        for query in ("query_variants=猫", "exclude_terms=人声", "exclude_asset_ids=as_0123456789ab"):
            resp = _post_image(main, f"/api/search/image?{query}", b"bad")
            assert resp.status_code == 400 and resp.json()["error"]["code"] == "INVALID_ARGUMENT"
            field = query.split("=", 1)[0]
            assert resp.json()["error"]["details"]["errors"][0]["field"] == field
            assert resp.json()["error"]["details"]["guide"] == "search"

        empty_ok = _post_image(
            main,
            "/api/search/image?exclude_terms=&exclude_asset_ids=&query_variants=&sort=relevance&diversity=off",
            red_bytes,
        )
        assert empty_ok.status_code == 200 and empty_ok.json()["total"] == 1

        for extra in (
            {"match_mode": "bogus"},
            {"match_mode": 123},
            {"query_variants": ["猫"]},
            {"exclude_terms": ["人声"]},
            {"exclude_asset_ids": ["as_0123456789ab"]},
        ):
            m_err = tool_err(main, "search_by_image", {"image_key": key, **extra})
            assert m_err["code"] == "INVALID_ARGUMENT" and m_err["details"]["guide"] == "search"

        svc = ctx.services.image_search
        with pytest.raises(CubbyError) as caught_mode:
            svc.search_by_image_bytes(host_principal(), red_bytes, "image/png", {"match_mode": "wrong"})
        assert caught_mode.value.code == "INVALID_ARGUMENT"
        assert caught_mode.value.details["guide"] == "search"
        assert caught_mode.value.details["errors"][0]["field"] == "match_mode"

        with pytest.raises(CubbyError) as caught_extra:
            svc.search_by_image_bytes(host_principal(), red_bytes, "image/png", {"exclude_terms": ["人声"]})
        assert caught_extra.value.code == "INVALID_ARGUMENT"
        assert caught_extra.value.details["errors"][0]["field"] == "exclude_terms"
