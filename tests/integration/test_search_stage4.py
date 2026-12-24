"""阶段 4 集成测试：四路召回、RRF 重排、match_reason 与降级（docs/05 §3）。"""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar

import numpy as np
import pytest
from numpy.typing import NDArray

from cubby_library.auth.principal import host_principal
from cubby_library.embedding.provider import EncoderSet
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder
from tests.helpers import (
    create_audio,
    create_image,
    create_video,
    harness,
    image_bytes,
    make_home,
    tool_ok,
)

FloatArray = NDArray[np.float32]


class QueryCountingText:
    def __init__(self) -> None:
        self.inner = FakeTextEncoder()
        self.model_name = self.inner.model_name
        self.query_calls = 0

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        self.query_calls += 1
        return self.inner.encode_texts(texts)


class QueryCountingImage:
    def __init__(self) -> None:
        self.inner = FakeImageEncoder()
        self.model_name = self.inner.model_name
        self.text_calls = 0
        self.image_calls = 0

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        self.text_calls += 1
        return self.inner.encode_texts(texts)

    def encode_images(self, images: Sequence[Any]) -> FloatArray:
        self.image_calls += 1
        return self.inner.encode_images(images)


class _GateText:
    model_name = "bge-small-zh-v1.5"

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        high = np.array([1.0, 0.0], dtype=np.float32)
        low = np.array([0.25, math.sqrt(1.0 - 0.25**2)], dtype=np.float32)
        return np.stack([high if ("橘猫" in text or text == "猫咪") else low for text in texts], axis=0)


class _GateImage:
    model_name = "chinese-clip-vit-b16"

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        return _GateText().encode_texts(texts)

    def encode_images(self, images: Sequence[Any]) -> FloatArray:
        low = np.array([0.25, math.sqrt(1.0 - 0.25**2)], dtype=np.float32)
        return np.stack([low for _ in images], axis=0)


def test_search_query_gate_excludes_low_similarity_candidates(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    encoders = EncoderSet(text=_GateText(), image=_GateImage())
    with harness(home, encoders=encoders) as (ctx, main, files):
        create_image(
            main,
            files,
            caption="橘猫窗台",
            description="这是一段足够长的橘猫窗台静物场景描述文字用于满足长度要求",
            tags=["宠物"],
            extra_keywords=[],
            attributes={},
        )
        create_image(
            main,
            files,
            data=image_bytes(color=(20, 40, 220)),
            caption="蓝色桌面",
            description="这是一段普通蓝色桌面静物场景描述文字用于满足长度要求内容",
            tags=["桌面"],
            extra_keywords=[],
            attributes={},
        )
        assert ctx.services.vectors.wait_idle(5.0)
        body = tool_ok(main, "search_assets", {"query": "猫咪", "limit": 20})
        assert body["total"] == 1
        assert [item["caption"] for item in body["items"]] == ["橘猫窗台"]


def test_search_query_case_insensitive_tag_route(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        asset = create_image(main, files, caption="Cosplay 舞台合影", tags=["Cosplay", "舞台"])["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        body = tool_ok(main, "search_assets", {"query": "COSPLAY"})
        item = next(item for item in body["items"] if item["asset_id"] == asset["asset_id"])
        assert "tag" in item["match_reason"]["routes"]
        assert item["match_reason"]["tags"] == ["cosplay"]


def _seed_library(main: Any, files: Any, ctx: Any) -> dict[str, dict[str, Any]]:
    cat = create_image(
        main,
        files,
        data=image_bytes(color=(220, 40, 40)),
        caption="窗台上的橘猫",
        tags=["室内", "暖光", "治愈"],
        extra_keywords=["懒猫"],
        attributes={"主体": "猫"},
    )["asset"]
    blue = create_image(
        main,
        files,
        data=image_bytes(color=(40, 60, 220)),
        caption="海报主视觉",
        tags=["设计", "平面", "商业"],
        extra_keywords=["海报"],
        attributes={"用途": "宣传"},
    )["asset"]
    sea = create_video(
        main,
        files,
        preview_bytes=image_bytes("JPEG", color=(40, 200, 80)),
        caption="海边日落短片",
        tags=["海边", "日落", "风景"],
        extra_keywords=["晚霞"],
        attributes={"景别": "全景"},
    )["asset"]
    rain = create_audio(
        main,
        files,
        "sfx",
        caption="雨声白噪音",
        tags=["雨声", "自然", "助眠"],
        extra_keywords=["白噪音"],
        attributes={"场景": "睡眠"},
    )["asset"]
    assert ctx.services.vectors.wait_idle(5.0)
    return {"cat": cat, "blue": blue, "sea": sea, "rain": rain}


def test_four_routes_match_reason_and_status(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        assets = _seed_library(main, files, ctx)

        text_hit = tool_ok(main, "search_assets", {"query": "喵星人"})
        assert text_hit["total"] == 1 and text_hit["notes"] == []
        item = text_hit["items"][0]
        assert item["asset_id"] == assets["cat"]["asset_id"]
        assert item["match_reason"]["routes"] == ["text"]
        assert item["match_reason"]["text_sim"] == 1.0
        assert item["match_reason"]["visual_sim"] is not None
        assert item["vector_status"] == {"text": "ready", "image": "ready"}

        audio_semantic = tool_ok(main, "search_assets", {"query": "雨滴"})
        assert audio_semantic["total"] == 1
        audio_item = audio_semantic["items"][0]
        assert audio_item["asset_id"] == assets["rain"]["asset_id"]
        assert audio_item["match_reason"]["routes"] == ["text"]
        assert audio_item["vector_status"] == {"text": "ready", "image": "unavailable"}

        visual_blue = tool_ok(main, "search_assets", {"query": "蓝色"})
        assert visual_blue["total"] == 1
        blue_item = visual_blue["items"][0]
        assert blue_item["asset_id"] == assets["blue"]["asset_id"]
        assert blue_item["match_reason"]["routes"] == ["visual"]
        assert blue_item["match_reason"]["visual_sim"] == 1.0
        assert blue_item["match_reason"]["text_sim"] is not None

        visual_green = tool_ok(main, "search_assets", {"query": "绿色"})
        assert visual_green["total"] == 1
        assert visual_green["items"][0]["asset_id"] == assets["sea"]["asset_id"]
        assert visual_green["items"][0]["match_reason"]["routes"] == ["visual"]

        tag_fulltext = tool_ok(main, "search_assets", {"query": "海边日落"})
        assert tag_fulltext["total"] >= 1
        sea_item = next(item for item in tag_fulltext["items"] if item["asset_id"] == assets["sea"]["asset_id"])
        routes = sea_item["match_reason"]["routes"]
        assert "tag" in routes and "fulltext" in routes
        assert "海边" in sea_item["match_reason"]["tags"]
        assert sea_item["match_reason"]["fulltext_terms"]
        assert sea_item["match_reason"]["exact"] == "caption"

        exact = tool_ok(main, "search_assets", {"query": "海报主视觉"})
        exact_item = next(item for item in exact["items"] if item["asset_id"] == assets["blue"]["asset_id"])
        assert exact_item["match_reason"]["exact"] == "caption"
        assert "fulltext" in exact_item["match_reason"]["routes"]

        filtered = tool_ok(
            main,
            "search_assets",
            {"query": "喵星人", "media_type": "audio"},
        )
        assert filtered["total"] == 0 and filtered["zero_hit"] is True
        assert filtered["notes"] == []
        assert filtered["zero_hit_stage"] == "no_candidate"
        assert "未召回到候选素材" in filtered["hint"]

        by_tag = tool_ok(
            main,
            "search_assets",
            {"query": "海报主视觉", "media_type": "image", "tags": ["设计"]},
        )
        assert by_tag["total"] == 1 and by_tag["items"][0]["asset_id"] == assets["blue"]["asset_id"]


def test_fulltext_unique_term_and_archived_semantic_keep_vectors(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        assets = _seed_library(main, files, ctx)
        unique = create_image(
            main,
            files,
            data=image_bytes(color=(230, 200, 50)),
            caption="静物画面",
            description="独特全文关键词：琥珀色玻璃瓶放在木桌上，旁有一盏旧台灯，画面安静。",
            tags=["静物", "桌面", "复古"],
            extra_keywords=["瓶罐"],
            attributes={"构图": "居中"},
        )["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        result = tool_ok(main, "search_assets", {"query": "琥珀色玻璃瓶"})
        assert result["total"] >= 1
        unique_item = next(item for item in result["items"] if item["asset_id"] == unique["asset_id"])
        assert "fulltext" in unique_item["match_reason"]["routes"]
        matched_terms = set(unique_item["match_reason"]["fulltext_terms"])
        assert {"琥珀", "色玻", "璃瓶"} <= matched_terms

        tool_ok(main, "archive_asset", {"asset_id": assets["cat"]["asset_id"]})
        active = tool_ok(main, "search_assets", {"query": "喵星人"})
        assert all(item["asset_id"] != assets["cat"]["asset_id"] for item in active["items"])
        archived = tool_ok(main, "search_assets", {"query": "喵星人", "status": "archived"})
        assert archived["total"] == 1 and archived["items"][0]["asset_id"] == assets["cat"]["asset_id"]
        assert archived["items"][0]["vector_status"]["text"] == "ready"


def test_rerank_exact_and_usage_features_and_query_encoding_once(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    text_encoder = QueryCountingText()
    image_encoder = QueryCountingImage()
    with harness(home, encoders=EncoderSet(text_encoder, image_encoder)) as (ctx, main, files):
        exact = create_image(
            main,
            files,
            data=image_bytes(color=(210, 120, 60)),
            caption="琥珀色玻璃瓶",
            tags=["排名", "测试", "素材"],
            extra_keywords=[],
            attributes={"主体": "玻璃瓶"},
        )["asset"]
        partial = create_image(
            main,
            files,
            data=image_bytes(color=(130, 170, 90)),
            caption="桌面静物画面",
            description="画面中有琥珀色玻璃瓶和旧台灯作为背景元素，光线柔和自然。",
            tags=["排名", "测试", "素材"],
            extra_keywords=[],
            attributes={"主体": "玻璃瓶"},
        )["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        ranks = tool_ok(main, "search_assets", {"query": "琥珀色玻璃瓶", "tags": ["排名"]})
        ordered_ids = [item["asset_id"] for item in ranks["items"]]
        assert ordered_ids.index(exact["asset_id"]) < ordered_ids.index(partial["asset_id"])
        assert (
            next(i for i in ranks["items"] if i["asset_id"] == exact["asset_id"])["match_reason"]["exact"] == "caption"
        )

        download_twice = tool_ok(main, "get_download_url", {"asset_id": exact["asset_id"]})
        assert download_twice["download_url"]
        tool_ok(main, "get_download_url", {"asset_id": exact["asset_id"]})
        boosted = tool_ok(main, "search_assets", {"query": "琥珀色玻璃瓶", "tags": ["排名"]})
        assert boosted["items"][0]["asset_id"] == exact["asset_id"]

        before_text = text_encoder.query_calls
        before_image = image_encoder.text_calls
        multiple = tool_ok(main, "search_assets", {"query": "琥珀色玻璃瓶"})
        assert multiple["total"] >= 1
        assert text_encoder.query_calls == before_text + 1
        assert image_encoder.text_calls == before_image + 1

        page = tool_ok(main, "search_assets", {"query": "琥珀色玻璃瓶", "tags": ["排名"], "limit": 1, "offset": 0})
        assert len(page["items"]) == 1 and page["total"] == 2
        second = tool_ok(main, "search_assets", {"query": "琥珀色玻璃瓶", "tags": ["排名"], "limit": 1, "offset": 1})
        assert len(second["items"]) == 1 and second["items"][0]["asset_id"] != page["items"][0]["asset_id"]
        sorted_asc = tool_ok(
            main, "search_assets", {"query": "琥珀色玻璃瓶", "tags": ["排名"], "sort": "created_at_asc"}
        )
        assert [i["created_at"] for i in sorted_asc["items"]] == sorted(i["created_at"] for i in sorted_asc["items"])


class _BrokenQueryEncoder:
    model_name = "chinese-clip-vit-b16"

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        raise RuntimeError("query tower failed")

    def encode_images(self, images: Sequence[Any]) -> FloatArray:
        return FakeImageEncoder().encode_images(images)


def test_visual_only_model_and_degraded_query_encoder(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(None, FakeImageEncoder())) as (ctx, main, files):
        blue = create_image(
            main,
            files,
            data=image_bytes(color=(40, 60, 220)),
            caption="海报主视觉",
            tags=["设计", "平面", "商业"],
            extra_keywords=["海报"],
            attributes={"用途": "宣传"},
        )["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        fetched = tool_ok(main, "get_asset", {"asset_id": blue["asset_id"]})
        assert fetched["vector_status"] == {"text": "unavailable", "image": "ready"}
        visual = tool_ok(main, "search_assets", {"query": "蓝色"})
        assert visual["total"] == 1 and visual["notes"] == ["vector: unavailable"]
        assert "部分语义检索不可用" in visual["hint"]
        assert visual["items"][0]["match_reason"]["routes"] == ["visual"]
        health = main.get("/api/health").json()
        assert health["retrieval"]["text_model"]["available"] is False
        assert health["retrieval"]["image_model"]["available"] is True

    broken_home = make_home(tmp_path / "broken")
    with harness(broken_home, encoders=EncoderSet(None, _BrokenQueryEncoder())) as (ctx, main, files):
        create_image(
            main,
            files,
            data=image_bytes(color=(40, 60, 220)),
            caption="海报主视觉",
            tags=["设计", "平面", "商业"],
            extra_keywords=["海报"],
            attributes={"用途": "宣传"},
        )
        assert ctx.services.vectors.wait_idle(5.0)
        degraded = tool_ok(main, "search_assets", {"query": "海报主视觉"})
        assert "visual: unavailable" in degraded["notes"] and "vector: unavailable" in degraded["notes"]
        assert degraded["total"] >= 1
        assert "向量模型当前不可用" in degraded["hint"]
        assert all("visual" not in item["match_reason"]["routes"] for item in degraded["items"])

    missing = make_home(tmp_path / "missing")
    with harness(missing, encoders=EncoderSet(FakeTextEncoder(), None)) as (ctx, main, files):
        cat = create_image(main, files, caption="窗台上的橘猫", tags=["室内", "暖光", "治愈"])["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        result = tool_ok(main, "search_assets", {"query": "喵星人"})
        assert result["total"] == 1 and result["items"][0]["asset_id"] == cat["asset_id"]
        assert result["notes"] == ["visual: unavailable"]
        health = main.get("/api/health").json()
        assert health["retrieval"]["image_model"]["available"] is False
        assert health["retrieval"]["coverage"]["image"]["ready"] == 0


def test_search_does_not_use_raw_sql_outside_storage(tmp_path: Path) -> None:
    """结构红线由 check_structure 守卫；此处补充运行期语义：无查询时 notes 为空。"""
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        create_audio(main, files, "bgm", caption="轻音乐")["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        listed = tool_ok(main, "search_assets", {"limit": 10})
        assert listed["total"] == 1 and listed["notes"] == []
        assert listed["items"][0]["match_reason"]["routes"] == []
        connection = sqlite3.connect(home / "data" / "library.db")
        try:
            assert connection.execute("SELECT COUNT(*) FROM asset_embeddings WHERE view='full'").fetchone()[0] == 1
            assert connection.execute("SELECT COUNT(*) FROM asset_embeddings WHERE modality='image'").fetchone()[0] == 0
        finally:
            connection.close()


def _unit_from_cosine(value: float) -> FloatArray:
    return np.array([value, math.sqrt(max(0.0, 1.0 - value * value))], dtype=np.float32)


class _CrossModalText:
    model_name = "bge-small-zh-v1.5"
    _QUERY = "清晨钢琴纯音乐"
    _VALUES: ClassVar[dict[str, float]] = {"音频": 0.72, "视频": 0.514, "图片": 0.512}

    def _vector(self, text: str) -> FloatArray:
        if text == self._QUERY:
            return _unit_from_cosine(1.0)
        for marker, value in self._VALUES.items():
            if marker in text and self._QUERY in text:
                return _unit_from_cosine(value)
        return _unit_from_cosine(0.2)

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        return np.stack([self._vector(text) for text in texts], axis=0).astype(np.float32)


class _CrossModalImage:
    model_name = "chinese-clip-vit-b16"

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        return _CrossModalText().encode_texts(texts)

    def encode_images(self, images: Sequence[Any]) -> FloatArray:
        return np.stack([_unit_from_cosine(0.419) for _ in images], axis=0).astype(np.float32)


def test_cross_modal_semantic_ranking_does_not_double_count_visual(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    encoders = EncoderSet(text=_CrossModalText(), image=_CrossModalImage())
    common_description = "用于跨模态语义权重校验的固定样本描述内容保持等长处理"
    with harness(home, encoders=encoders) as (ctx, main, files):
        audio_id = create_audio(
            main,
            files,
            "bgm",
            caption="音频 清晨钢琴纯音乐",
            description=common_description,
            tags=["素材", "测试"],
            extra_keywords=["备注"],
            attributes={"说明": "测试"},
        )["asset"]["asset_id"]
        video_id = create_video(
            main,
            files,
            preview_bytes=image_bytes("JPEG", color=(220, 80, 40)),
            caption="视频 清晨钢琴纯音乐",
            description=common_description,
            tags=["素材", "测试"],
            extra_keywords=["备注"],
            attributes={"说明": "测试"},
        )["asset"]["asset_id"]
        image_id = create_image(
            main,
            files,
            data=image_bytes(color=(220, 80, 40)),
            caption="图片 清晨钢琴纯音乐",
            description=common_description,
            tags=["素材", "测试"],
            extra_keywords=["备注"],
            attributes={"说明": "测试"},
        )["asset"]["asset_id"]
        assert ctx.services.vectors.wait_idle(5.0)
        # 对齐非目标索引列的 token 数，避免文件名/分类词 dl 差异经 BM25 min-max 放大，专测跨模态语义权重。
        raw_conn = sqlite3.connect(home / "data" / "library.db")
        try:
            raw_conn.execute(
                "UPDATE assets_token_fts SET category_text='测试分类', filename='sample' WHERE asset_id IN (?, ?, ?)",
                (audio_id, video_id, image_id),
            )
            raw_conn.commit()
        finally:
            raw_conn.close()
        result = tool_ok(main, "search_assets", {"query": "清晨钢琴纯音乐"})
        assert result["total"] == 3
        assert result["items"][0]["media_type"] == "audio"
        assert result["items"][0]["match_reason"]["visual_sim"] is None
        assert result["items"][1]["match_reason"]["visual_sim"] == pytest.approx(0.419, abs=1e-3)


class _WeakLexicalText:
    model_name = "bge-small-zh-v1.5"

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        return np.stack(
            [_unit_from_cosine(1.0 if text == "城市马拉松比赛" else 0.3) for text in texts],
            axis=0,
        ).astype(np.float32)


class _WeakLexicalImage:
    model_name = "chinese-clip-vit-b16"

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        return _WeakLexicalText().encode_texts(texts)

    def encode_images(self, images: Sequence[Any]) -> FloatArray:
        return np.stack([_unit_from_cosine(0.3) for _ in images], axis=0).astype(np.float32)


def test_partial_tag_match_does_not_bypass_semantic_gate(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    encoders = EncoderSet(text=_WeakLexicalText(), image=_WeakLexicalImage())
    with harness(home, encoders=encoders) as (ctx, main, files):
        create_image(
            main,
            files,
            caption="城市街道夜景",
            description="这是一段足够长的城市街道夜景描述文字用于满足长度要求内容",
            tags=["城市", "街景"],
            extra_keywords=["夜景"],
            attributes={"场景": "街道"},
        )
        assert ctx.services.vectors.wait_idle(5.0)
        result = tool_ok(main, "search_assets", {"query": "城市马拉松比赛"})
        assert result["total"] == 0 and result["zero_hit"] is True


def test_vocabulary_alias_additive_expansion_keeps_original_and_hard_filters(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        cat = create_image(
            main,
            files,
            caption="窗台上的橘猫",
            description="这是一段足够长的窗台橘猫静物场景描述文字用于满足长度要求",
            tags=["橘猫", "室内"],
            extra_keywords=[],
            attributes={},
        )["asset"]
        literal = create_image(
            main,
            files,
            data=image_bytes(color=(120, 110, 100)),
            caption="手办静物摆件",
            description="手办静物摆件细节说明文字用于满足入库长度规范要求",
            tags=["毛孩子"],
            extra_keywords=[],
            attributes={},
        )["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        before = tool_ok(main, "search_assets", {"query": "毛孩子"})
        assert [item["asset_id"] for item in before["items"]] == [literal["asset_id"]]

        saved = main.put(
            "/api/vocabulary",
            json={"version": 1, "groups": [], "aliases": {"毛孩子": "橘猫"}, "forbidden": []},
        )
        assert saved.status_code == 200

        result, diagnostics = ctx.services.search.search_with_diagnostics(host_principal(), {"query": "毛孩子"})
        got_ids = {item["asset_id"] for item in result["items"]}
        assert got_ids == {cat["asset_id"], literal["asset_id"]}
        cat_item = next(item for item in result["items"] if item["asset_id"] == cat["asset_id"])
        assert cat_item["match_reason"]["text_sim"] == 1.0
        assert "tag" in cat_item["match_reason"]["routes"] and "橘猫" in cat_item["match_reason"]["tags"]
        assert diagnostics["query"] == "毛孩子" and diagnostics["original_query"] == "毛孩子"
        assert diagnostics["applied_aliases"] == {"毛孩子": "橘猫"}
        assert diagnostics["alias_variants"] == ["橘猫"] and diagnostics["query_variants"] == ["橘猫"]

        # 硬过滤保持精确匹配，不被别名补充变体绕过：显式 tags=['毛孩子'] 只返回含该标签的资产。
        hard_tags = tool_ok(main, "search_assets", {"query": "毛孩子", "tags": ["毛孩子"]})
        assert [item["asset_id"] for item in hard_tags["items"]] == [literal["asset_id"]]
        filtered = tool_ok(main, "search_assets", {"query": "毛孩子", "tags": ["橘猫"]})
        assert [item["asset_id"] for item in filtered["items"]] == [cat["asset_id"]]

        # 用量事件记录用户原始查询文字而非规范词。
        with sqlite3.connect(ctx.services.search.db_path) as conn:
            logged = conn.execute(
                "SELECT query FROM usage_events WHERE event_type='search' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        assert logged is not None and logged[0] == "毛孩子"

        # 词表更新清空别名后立即恢复仅原词结果，无需重启。
        assert (
            main.put(
                "/api/vocabulary",
                json={"version": 2, "groups": [], "aliases": {}, "forbidden": []},
            ).status_code
            == 200
        )
        after = tool_ok(main, "search_assets", {"query": "毛孩子"})
        assert [item["asset_id"] for item in after["items"]] == [literal["asset_id"]]


def test_corrupted_vocabulary_does_not_break_search(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        asset = create_image(
            main,
            files,
            caption="窗台上的橘猫",
            description="这是一段足够长的窗台橘猫静物场景描述文字用于满足长度要求",
            tags=["橘猫", "室内"],
            extra_keywords=[],
            attributes={},
        )["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        (home / "config").mkdir(parents=True, exist_ok=True)
        (home / "config" / "vocabulary.json").write_text("{bad json", encoding="utf-8")
        result = tool_ok(main, "search_assets", {"query": "橘猫"})
        assert result["total"] == 1 and result["items"][0]["asset_id"] == asset["asset_id"]
