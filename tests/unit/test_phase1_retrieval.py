"""Phase 1 检索确定性硬伤清零专项测试（D-098：docs/05 §3、§3.6）。"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from cubby_library.embedding.cache import LoadedVectors
from cubby_library.embedding.provider import EncoderSet
from cubby_library.errors import CubbyError
from cubby_library.interfaces.mcp.descriptions import INSTRUCTIONS
from cubby_library.interfaces.mcp.tool_definitions import _get_contract_tool, tool_definitions
from cubby_library.retrieval.features import (
    exact_match_score,
    fulltext_coverage,
    tag_coverage,
)
from cubby_library.retrieval.gate import (
    admission_evidence,
    effective_neg_terms,
    semantic_cutoff_allows,
    weak_audio_text_relevance_floor,
)
from cubby_library.retrieval.routes import (
    FulltextRouteResult,
    fulltext_route,
    fulltext_route_index,
    parse_query_plan,
    tokenize_query,
)
from cubby_library.services import search_hints as hints
from cubby_library.services.search_ranking import RankingInputs, rank_query_candidates
from cubby_library.storage import search as storage_search
from cubby_library.storage.asset_terms import rank_tag_matches
from cubby_library.storage.assets import (
    ScoringRow,
    candidate_filter_sql,
    delete_fts_row,
    get_asset_row,
    insert_fts_row,
    rebuild_fts_row,
)
from cubby_library.storage.db import MIGRATIONS, connect, get_schema_version, migrate
from cubby_library.storage.search import token_fts_candidates
from cubby_library.storage.token_index import (
    attributes_search_text,
    build_token_columns,
    category_search_terms,
    filename_search_parts,
    fts_match_expr,
    index_tokens,
    is_ascii_word,
    term_weight,
    text_contains_term,
)
from cubby_library.storage.usage import count_usage_by_asset, record_usage
from cubby_library.validation import load_schema, validate_schema
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder
from tests.helpers import create_audio, create_image, harness, image_bytes, make_home, tool_ok


def _scoring_row(asset_id: str, media_type: str = "video", **overrides: Any) -> ScoringRow:
    data: dict[str, Any] = {
        "asset_id": asset_id,
        "media_type": media_type,
        "caption": "测试标题",
        "description": "测试描述内容二十字以上用于单元测试占位说明",
        "extra_keywords": [],
        "attributes": {},
        "transcript": "",
        "preview_key": None,
        "created_at": "2026-12-24T00:00:00Z",
    }
    data.update(overrides)
    return ScoringRow(**data)


def _insert_asset(
    conn: sqlite3.Connection,
    asset_id: str,
    caption: str,
    *,
    status: str = "active",
    media_type: str = "video",
    category: str = "clip",
    tags: tuple[str, ...] = (),
    extra: tuple[str, ...] = (),
    filename: str = "",
    attrs: dict[str, Any] | None = None,
) -> None:
    stamp = "2026-12-24T00:00:00Z"
    prefix = {"video": "videos", "image": "images", "audio": "audios"}[media_type]
    ext = {"video": "mp4", "image": "png", "audio": "mp3"}[media_type]
    tech = {"source_filename": filename or f"{asset_id}.{ext}", "duration": 3.5}
    if media_type == "video":
        tech.update({"width": 1920, "height": 1080})
    if media_type == "image":
        tech = {"source_filename": filename or f"{asset_id}.png"}
        category = ""
    conn.execute(
        "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, category, caption, description, "
        "extra_keywords_json, attributes_json, transcript, technical_json, status, created_at, updated_at) "
        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?)",
        (
            asset_id,
            f"{prefix}/2026/12/{asset_id[-12:]}.{ext}",
            asset_id[-12:].ljust(64, "0"),
            media_type,
            category,
            caption,
            caption + " 的详细描述内容用于覆盖字段测试二十字",
            json.dumps(list(extra), ensure_ascii=False),
            json.dumps(attrs or {}, ensure_ascii=False),
            json.dumps(tech, ensure_ascii=False),
            status,
            stamp,
            stamp,
        ),
    )
    for tag in tags:
        conn.execute(
            "INSERT INTO asset_tags(asset_id, tag, origin, created_at) VALUES(?, ?, 'user', ?)",
            (asset_id, tag, stamp),
        )
        conn.execute(
            "INSERT OR IGNORE INTO asset_terms(asset_id, kind, term) VALUES(?, 'tag', ?)",
            (asset_id, tag.casefold()),
        )
    row = get_asset_row(conn, asset_id)
    assert row is not None
    insert_fts_row(conn, row, list(tags))
    conn.commit()


def test_token_index_pure_functions() -> None:
    assert term_weight("船") == 0.5 and term_weight("海边") == 1.0
    assert is_ascii_word("cat") and not is_ascii_word("猫咪") and not is_ascii_word("cat2!") and not is_ascii_word(" ")
    assert text_contains_term("a cat sits", "CAT") and not text_contains_term("category", "cat")
    assert text_contains_term("海边日落", "边日") and not text_contains_term("海边", "船")

    attrs = attributes_search_text({"水印": False, "人像": True, "场景": "海边", "跳过": None, " ": "x", "iso": 100})
    assert "水印 无 无水印" in attrs and "人像 有 有人像" in attrs and "场景 海边" in attrs and "跳过" not in attrs
    assert "iso 100" in attrs and attrs.index("iso") < attrs.index("人像")

    fp = filename_search_parts("海边_日落-航拍.2026.mp4")
    assert "海边_日落-航拍.2026.mp4" in fp and "海边_日落-航拍.2026" in fp and "海边" in fp
    assert filename_search_parts("   ") == ""
    assert category_search_terms("image", "") == "图片 图像"
    assert category_search_terms("video", "clip") == "视频 视频片段"
    assert category_search_terms("audio", "bgm") == "音频 背景音乐"
    assert category_search_terms("audio", "unknown") == "音频"

    long_tokens = index_tokens("海边日落与cat", include_single_char=False).split()
    assert "海" not in long_tokens and "海边" in long_tokens and "cat" in long_tokens
    short_tokens = index_tokens("船 船", include_single_char=True).split()
    assert short_tokens.count("船") == 1
    cols = build_token_columns(
        caption="海边日落",
        tags=["海边"],
        extra_keywords=["晚霞"],
        description="海边日落描述",
        source_filename="sea_sunset.mp4",
        media_type="video",
        category="clip",
        attributes={"水印": False},
        transcript="旁白",
    )
    assert len(cols) == 8 and "sea_sunset.mp4" not in cols[4] and "mp4" in cols[4] and "水印" in cols[6]


def test_fts_match_expr_and_phrase_contiguity(tmp_path: Path) -> None:
    assert fts_match_expr([]) == "" and fts_match_expr(["  "]) == ""
    expr = fts_match_expr(["船", "海边", "城市夜景", "cat", "x"])
    assert '"船"' in expr and '"海边"' in expr and '"城市 市夜 夜景"' in expr and '"cat"*' in expr and '"x"' in expr

    db = tmp_path / "t.db"
    migrate(db)
    conn = connect(db)
    try:
        _insert_asset(conn, "as_000000000001", "城市风光与城市规划夜景")
        _insert_asset(conn, "as_000000000002", "城市场景与风光")
        assert "as_000000000001" in [aid for aid, _ in token_fts_candidates(conn, ["城市规划"], 10)]
        # “市风光”是“城市风光”的连续子串，短语应命中；打乱顺序的“市光风”不连续则不得命中
        assert "as_000000000001" in [aid for aid, _ in token_fts_candidates(conn, ["市风光"], 10)]
        assert token_fts_candidates(conn, ["市光风"], 10) == []
        assert "as_000000000001" in [aid for aid, _ in token_fts_candidates(conn, ["市规划"], 10)]
    finally:
        conn.close()


def test_migration_v5_to_v6_backup_and_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "library.db"
    backup_dir = tmp_path / "backups"
    assert migrate(db, migrations=MIGRATIONS[:5]) == 5
    conn = connect(db)
    try:
        # 在 v5 库上写入 v5 结构的数据（此时 assets_token_fts 尚不存在）
        conn.execute(
            "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, category, caption, description, "
            "extra_keywords_json, attributes_json, transcript, technical_json, status, created_at, updated_at) "
            "VALUES('as_0000000000a1', 'videos/2026/12/0000000000a1.mp4', ?, 'video', 'clip', ?, ?, ?, '{}', '', ?, "
            "'active', '2026-12-24T00:00:00Z', '2026-12-24T00:00:00Z')",
            (
                "a" * 64,
                "迁移前资产",
                "迁移前资产 的详细描述内容用于覆盖字段测试二十字",
                json.dumps(["晚霞"], ensure_ascii=False),
                json.dumps({"source_filename": "before.mp4", "duration": 3.5}),
            ),
        )
        conn.execute(
            "INSERT INTO asset_tags(asset_id, tag, origin, created_at) "
            "VALUES('as_0000000000a1', '海边', 'user', '2026-12-24T00:00:00Z')"
        )
        # 模拟 v5 旧 FTS：tags 列混入 extra_keywords
        conn.execute(
            "INSERT INTO assets_fts(asset_id, caption, description, tags, extra_keywords, transcript, attributes_text) "
            "VALUES(?, ?, ?, ?, ?, '', '')",
            ("as_0000000000a1", "迁移前资产", "迁移前资产 的详细描述内容用于覆盖字段测试二十字", "海边 晚霞", "晚霞"),
        )
        conn.commit()
    finally:
        conn.close()

    assert migrate(db, migrations=MIGRATIONS[:6], backup_dir=backup_dir) == 6
    assert list(backup_dir.glob("*.db")) or list(backup_dir.iterdir()), "迁移前必须生成备份"
    conn = connect(db)
    try:
        assert get_schema_version(conn) == 6
        assert conn.execute("SELECT count(*) FROM assets_token_fts").fetchone()[0] == 1
        tag_col = conn.execute("SELECT tags FROM assets_fts WHERE asset_id = 'as_0000000000a1'").fetchone()[0]
        assert "晚霞" not in tag_col and "海边" in tag_col
        assert token_fts_candidates(conn, ["before"], 10)[0][0] == "as_0000000000a1"
    finally:
        conn.close()

    # 迁移 handler 失败时同事务整体回滚，版本保持 5 且新表不存在
    db2 = tmp_path / "rollback.db"
    migrate(db2, migrations=MIGRATIONS[:5])

    def boom(_conn: sqlite3.Connection) -> int:
        raise RuntimeError("回填中断测试")

    monkeypatch.setattr(storage_search, "rebuild_all_fts", boom)
    with pytest.raises(CubbyError):
        migrate(db2)
    conn2 = connect(db2)
    try:
        assert get_schema_version(conn2) == 5
        tables = {r[0] for r in conn2.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "assets_token_fts" not in tables
    finally:
        conn2.close()


def test_fts_maintenance_and_rebuild(tmp_path: Path) -> None:
    db = tmp_path / "t.db"
    migrate(db)
    conn = connect(db)
    try:
        _insert_asset(conn, "as_000000000001", "海边日落", tags=("海边",), extra=("晚霞",))
        base_row = get_asset_row(conn, "as_000000000001")
        assert base_row is not None
        new_desc = "城市夜景灯光航拍详细描述内容二十字以上用于测试"
        conn.execute(
            "UPDATE assets SET caption='城市夜景', description=? WHERE asset_id='as_000000000001'", (new_desc,)
        )
        row = replace(
            base_row,
            caption="城市夜景",
            description=new_desc,
            extra_keywords=[],
        )
        rebuild_fts_row(conn, row, ["城市"])
        assert token_fts_candidates(conn, ["海边"], 10) == []
        assert token_fts_candidates(conn, ["城市"], 10)[0][0] == "as_000000000001"
        delete_fts_row(conn, "as_000000000001")
        assert conn.execute("SELECT count(*) FROM assets_token_fts").fetchone()[0] == 0
        assert storage_search.rebuild_all_fts(conn) == 1
        assert token_fts_candidates(conn, ["城市"], 10)[0][0] == "as_000000000001"
    finally:
        conn.close()


def test_fulltext_500_distractors_global_bm25_and_filter_pushdown(tmp_path: Path) -> None:
    db = tmp_path / "t.db"
    migrate(db)
    conn = connect(db)
    try:
        for i in range(500):
            cap = "城市街景素材" if i % 2 == 0 else "夜景灯光素材"
            _insert_asset(conn, f"as_{i:012d}", cap, media_type="video")
        target_id = "as_ffffffffffff"
        _insert_asset(conn, target_id, "城市夜景航拍", media_type="image")
        # 所有干扰项都带“城市”或“夜景”单个词，只有目标同时具备两词，排在 BM25 第一
        res = fulltext_route_index(conn, None, ["城市", "夜景"], k=50)
        assert res.ids[0] == target_id and res.bm25_raw[target_id] > 0
        assert res.details == {}

        # 硬过滤（media_type=image）先于 LIMIT 生效：即使 k=1 也不会被排在前的 video 干扰项占满
        filter_sql, filter_params = candidate_filter_sql(
            status="active",
            media_type="image",
            category=None,
            owner=None,
            batch_id=None,
            include_tags=None,
            exclude_tags=None,
            duration_min=None,
            duration_max=None,
        )
        only_image = fulltext_route_index(
            conn,
            None,
            ["城市", "夜景"],
            k=1,
            filter_sql=filter_sql,
            filter_params=filter_params,
        )
        assert only_image.ids == (target_id,)

        # 内存版 fulltext_route 用词项匹配与权重排序
        sample = get_asset_row(conn, "as_000000000000")
        assert sample is not None
        rows = [
            replace(sample, asset_id="as_0000000000f1", caption="只含城市"),
            replace(sample, asset_id="as_0000000000f2", caption="城市夜景航拍"),
        ]
        mem = fulltext_route(conn, rows, {}, ["城市", "夜景"], k=5)
        assert mem.ids == ("as_0000000000f2", "as_0000000000f1") and mem.details["as_0000000000f1"] == ["城市"]
    finally:
        conn.close()


def test_rank_tag_matches_250_single_char_distractors_and_rules(tmp_path: Path) -> None:
    db = tmp_path / "t.db"
    migrate(db)
    conn = connect(db)
    try:
        for i in range(250):
            _insert_asset(conn, f"as_{i:012d}", f"干扰 {i}", tags=("城", "市"))
        _insert_asset(conn, "as_ffffffffffff", "目标城市", tags=("城市",))
        _insert_asset(conn, "as_eeeeeeeeeeee", "英文标签", tags=("category",), extra=("cat",))

        rows = rank_tag_matches(
            conn,
            status="active",
            query_norm="城市",
            terms=["城市"],
            tag_weight=1.0,
            keyword_weight=0.5,
            k=10,
        )
        assert rows[0][0] == "as_ffffffffffff"
        assert rows[0][1] > 0 and all(score == 0 for _aid, score in rows[1:] if score == 0)
        assert len(rows) == 1  # 单字“城”/“市”标签不含完整词“城市”，不再被 instr 反向污染

        # 纯 ASCII 词只精确匹配标签，category 不命中查询 cat 的标签路精确项（cat 关键词除外）
        cat_rows = rank_tag_matches(
            conn,
            status="active",
            query_norm="cat",
            terms=["cat"],
            tag_weight=1.0,
            keyword_weight=0.5,
            k=10,
        )
        assert cat_rows and cat_rows[0][0] == "as_eeeeeeeeeeee"

        # 关键词每词最多计一次关键词分
        assert (
            rank_tag_matches(
                conn,
                status="active",
                query_norm="不存在",
                terms=["不存在"],
                tag_weight=1.0,
                keyword_weight=0.5,
                k=10,
            )
            == []
        )
        assert (
            rank_tag_matches(conn, status="active", query_norm="x", terms=[], tag_weight=1.0, keyword_weight=0.5, k=10)
            == []
        )
        assert (
            rank_tag_matches(
                conn, status="active", query_norm="城市", terms=["城市"], tag_weight=1.0, keyword_weight=0.5, k=0
            )
            == []
        )
    finally:
        conn.close()


def test_features_weighted_coverage_filename_and_attributes() -> None:
    assert tag_coverage(["船"], [], "船 海边", ["船", "海边"]) == pytest.approx(0.5 / 1.5)
    assert tag_coverage([], ["海边"], "船 海边", ["船", "海边"]) == pytest.approx(0.5 / 1.5)
    assert tag_coverage(["x"], [], "q", []) == 0.0

    cov = fulltext_coverage(
        caption="一只猫",
        description="",
        tags=[],
        extra_keywords=[],
        transcript="",
        attributes={"水印": False},
        terms=["水印", "cat", "船"],
        source_filename="boat_01.jpg",
    )
    # “水印”（2 字权重 1.0）在属性文本命中；cat 与“船”未命中；总权重 1.0+1.0+0.5=2.5
    assert cov == pytest.approx(1.0 / 2.5)
    assert (
        fulltext_coverage(
            caption="a cat sits",
            description="",
            tags=[],
            extra_keywords=[],
            transcript="",
            attributes={},
            terms=["cat"],  # ASCII 词边界命中
        )
        == 1.0
    )
    assert (
        fulltext_coverage(
            caption="category",
            description="",
            tags=[],
            extra_keywords=[],
            transcript="",
            attributes={},
            terms=["cat"],  # 词边界不匹配 category
        )
        == 0.0
    )

    assert exact_match_score("标题", [], {}, "海边_日落", "海边_日落_航拍.mp4") == (0.85, "filename")
    assert exact_match_score("标题", [], {}, "海边_日落.mp4", "海边_日落.mp4") == (1.0, "filename")
    assert exact_match_score("标题", [], {}, "船", "海边_船.mp4")[0] == 0.3
    assert exact_match_score("标题", [], {}, "", "海边_船.mp4") == (0.0, None)


def test_gate_negation_direct_hit_and_semantic_cutoff() -> None:
    row = _scoring_row("as_1", extra_keywords=["女声"], source_filename="")
    base: dict[str, Any] = {
        "query_norm": "音乐",
        "terms": ["音乐"],
        "tag_hit": False,
        "fulltext_hit": False,
        "text_score": 0.9,
        "visual_score": None,
        "text_floor": 0.51,
        "visual_floor": 0.44,
    }
    neg = admission_evidence(row, tags=["人声"], neg_terms=("人声",), **base)
    assert neg.negated and not neg.admitted and neg.matched_by is None and neg.to_dict()["negated"] is True

    # 否定词命中 extra_keywords 也阻断
    neg_kw = admission_evidence(row, tags=[], neg_terms=("女声",), **base)
    assert neg_kw.negated and not neg_kw.admitted

    # 以无/非/不/未开头的标签不误伤；1 字否定词只精确匹配
    clean = admission_evidence(row, tags=["无人声"], neg_terms=("人声",), **base)
    assert not clean.negated
    single = admission_evidence(row, tags=["轮船"], neg_terms=("船",), **base)
    assert not single.negated
    single_exact = admission_evidence(row, tags=["船"], neg_terms=("船",), **base)
    assert single_exact.negated

    direct = admission_evidence(row, tags=[], direct_hit=True, neg_terms=(), **base)
    assert direct.admitted and direct.matched_by == "field_exact"

    assert effective_neg_terms(("人声", "水印"), ("人声",)) == ("水印",)
    assert weak_audio_text_relevance_floor("bge-small-zh-v1.5") == 0.50
    assert weak_audio_text_relevance_floor("other-model") == 0.50
    assert semantic_cutoff_allows("visual_sim", 0.5, 1.0, ratio=0.83) is False
    assert semantic_cutoff_allows(None, 0.5, 1.0) is True


def test_loaded_vectors_scores_for() -> None:
    loaded = LoadedVectors(["a", "b", "c"], np.array([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]], dtype=np.float32))
    scores = loaded.scores_for(np.array([1.0, 0.0], dtype=np.float32), ["c", "a", "missing"])
    assert scores == {"c": 1.0, "a": 1.0}
    assert loaded.scores_for(np.array([1.0, 0.0], dtype=np.float32), []) == {}
    with pytest.raises(CubbyError):
        loaded.scores_for(np.array([1.0, 0.0, 0.0], dtype=np.float32), ["a"])


def test_weak_items_excludes_negated_audio_floor_and_semantic_order(tmp_path: Path) -> None:
    db = tmp_path / "t.db"
    migrate(db)
    conn = connect(db)
    rows = {
        "as_a001": _scoring_row("as_a001", "audio", caption="a1"),  # 0.49 < 音频弱门槛 0.50
        "as_a002": _scoring_row("as_a002", "audio", caption="a2"),  # 0.52 入弱参考
        "as_a003": _scoring_row("as_a003", "audio", caption="a3"),  # 0.58 语义最高排最前
        "as_a004": _scoring_row("as_a004", "audio", caption="a4"),  # 0.59 但命中否定词被排除
        "as_b001": _scoring_row("as_b001", "image", caption="b1"),
        "as_b002": _scoring_row("as_b002", "image", caption="b2"),
    }
    tags_map = {"as_a004": ["人声"]}
    text_scores = {"as_a001": 0.49, "as_a002": 0.52, "as_a003": 0.58, "as_a004": 0.59, "as_b001": 0.3, "as_b002": 0.3}
    visual_scores = {"as_b001": 0.435, "as_b002": 0.435}
    inputs = RankingInputs(
        query_norm="独特查询",
        terms=["独特查询"],
        sort="relevance",
        fused={aid: 0.01 for aid in rows},
        tag_ids=(),
        fulltext_result=FulltextRouteResult((), {}, {}),
        text_scores=text_scores,
        visual_scores=visual_scores,
        notes=[],
        text_model="bge-small-zh-v1.5",
        image_model="chinese-clip-vit-b16",
        neg_terms=("人声",),
    )
    try:
        ordered, _p, _d, weak = rank_query_candidates(conn, rows, tags_map, inputs)
        assert ordered == []
        # b1/b2 语义值 max(0.3, 0.435)=0.435 入弱参考；a4 被否定排除；a3(0.58) > a2(0.52) > b(0.435)，同分 asset_id 升序
        assert [r.asset_id for r in weak] == ["as_a003", "as_a002", "as_b001", "as_b002"]
    finally:
        conn.close()


def test_search_hints_all_branches() -> None:
    assert hints.resolve_zero_hit_stage(3, 10, [], 5) == "none"
    assert hints.resolve_zero_hit_stage(0, 0, ["vector: unavailable", "visual: unavailable"], 0) == "hard_filter_empty"
    assert hints.resolve_zero_hit_stage(0, 5, ["vector: unavailable", "visual: unavailable"], 0) == "vector_not_ready"
    assert hints.resolve_zero_hit_stage(0, 5, [], 0) == "no_candidate"
    assert hints.resolve_zero_hit_stage(0, 5, [], 3) == "admission_rejected"

    assert hints.build_search_hint(total=1, zero_hit_stage="none", notes=[]) == ""
    assert "cubby models pull" in hints.build_search_hint(total=1, zero_hit_stage="none", notes=["vector: unavailable"])
    assert "部分语义检索不可用" in hints.build_search_hint(
        total=1, zero_hit_stage="none", notes=["vector: unavailable", "其他降级"]
    )
    assert (
        hints.build_search_hint(total=0, zero_hit_stage="hard_filter_empty", notes=[]) == hints.HARD_FILTER_EMPTY_HINT
    )
    assert hints.build_search_hint(total=0, zero_hit_stage="vector_not_ready", notes=[]) == hints.VECTOR_NOT_READY_HINT
    assert hints.build_search_hint(total=0, zero_hit_stage="no_candidate", notes=[]) == hints.NO_CANDIDATE_HINT
    weak_hint = hints.build_search_hint(
        total=0,
        zero_hit_stage="admission_rejected",
        notes=["vector: unavailable", "visual: unavailable"],
        weak_count=2,
        has_explicit_filter=True,
    )
    assert hints.ADMISSION_REJECTED_WEAK_HINT in weak_hint and "过滤过严" in weak_hint
    no_weak = hints.build_search_hint(
        total=0, zero_hit_stage="admission_rejected", notes=["vector: unavailable"], weak_count=0
    )
    assert hints.ADMISSION_REJECTED_HINT in no_weak and "部分语义检索不可用" in no_weak
    both_no_weak = hints.build_search_hint(
        total=0, zero_hit_stage="admission_rejected", notes=["vector: unavailable", "visual: unavailable"], weak_count=0
    )
    assert both_no_weak == hints.ADMISSION_REJECTED_HINT
    assert (
        hints.build_search_hint(total=0, zero_hit_stage="none", notes=[])
        == "未找到匹配资产：可检查查询词或换个关键词后重试"
    )

    assert hints.has_explicit_filter({"status": "archived"}) is True
    assert hints.has_explicit_filter({"tags": ["猫"]}) is True
    assert hints.has_explicit_filter({"status": "active", "media_type": None, "tags": []}) is False

    summary = hints.build_filter_summary(
        {
            "media_type": "video",
            "category": "bgm",
            "status": "archived",
            "tags": ["秘密标签"],
            "exclude_tags": ["x"],
            "duration_min": 1,
            "duration_max": None,
        }
    )
    assert summary == {
        "media_type": "video",
        "category": "bgm",
        "status": "archived",
        "include_tag_count": 1,
        "exclude_tag_count": 1,
        "has_duration_filter": True,
    }
    assert hints.build_filter_summary({"status": "active"})["include_tag_count"] == 0

    items = [{"asset_id": f"as_{i:012d}"} for i in range(15)] + [{"no_id": 1}]
    meta = hints.build_search_usage_meta(total=20, empty_query=False, zero_hit_stage="none", items=items, filters={})
    assert len(meta["top_ids"]) == 10 and meta["top_ids"][0] == "as_000000000000"
    counts = hints.empty_stage_counts(7)
    assert counts["hard_filter_pool"] == 7 and counts["admitted"] == 7 and counts["fused"] == 0


def _seed_phase1_library(main: Any, files: Any) -> dict[str, Any]:
    target_img = create_image(
        main,
        files,
        data=image_bytes(color=(220, 80, 40)),
        caption="富士山湖边倒影照片",
        source_filename="kawaguchiko_fuji_dawn_2026.jpg",
        tags=["湖泊", "雪山"],
    )["asset"]
    boat_img = create_image(
        main,
        files,
        data=image_bytes(color=(40, 160, 90)),
        caption="港口一叶小船停靠",
        source_filename="harbor_boat.jpg",
        tags=["船", "港口"],
    )["asset"]
    clean_bgm = create_audio(
        main,
        files,
        "bgm",
        data=b"ID3-clean-bgm-bytes-0001",
        caption="轻快背景音乐纯旋律",
        source_filename="light_bgm.mp3",
        tags=["背景音乐", "轻快"],
    )["asset"]
    vocal_bgm = create_audio(
        main,
        files,
        "bgm",
        data=b"ID3-vocal-bgm-bytes-0002",
        caption="带人声旁白的背景歌曲",
        source_filename="vocal_bgm.mp3",
        tags=["背景音乐", "人声"],
    )["asset"]
    return {"img": target_img, "boat": boat_img, "clean": clean_bgm, "vocal": vocal_bgm}


def test_phase1_end_to_end_filename_literal_negation_direct_and_schema(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        seeded = _seed_phase1_library(main, files)
        assert ctx.services.vectors.wait_idle(5.0)

        fn_res = tool_ok(main, "search_assets", {"query": "kawaguchiko"})
        validate_schema("search_response.json", fn_res)
        assert fn_res["zero_hit"] is False and fn_res["zero_hit_stage"] == "none"
        assert fn_res["items"][0]["asset_id"] == seeded["img"]["asset_id"]
        assert fn_res["items"][0]["match_reason"]["exact"] == "filename"

        single = tool_ok(main, "search_assets", {"query": "船"})
        validate_schema("search_response.json", single)
        assert single["zero_hit"] is False and single["zero_hit_stage"] == "none"
        assert seeded["boat"]["asset_id"] in [i["asset_id"] for i in single["items"]]

        neg = tool_ok(main, "search_assets", {"query": "无人声的背景音乐"})
        validate_schema("search_response.json", neg)
        normal_ids = [i["asset_id"] for i in neg["items"]]
        weak_ids = [i["asset_id"] for i in neg["weak_items"]]
        assert seeded["clean"]["asset_id"] in normal_ids
        assert seeded["vocal"]["asset_id"] not in normal_ids and seeded["vocal"]["asset_id"] not in weak_ids

        by_id = tool_ok(main, "search_assets", {"query": seeded["img"]["asset_id"]})
        assert by_id["items"][0]["asset_id"] == seeded["img"]["asset_id"]
        assert by_id["items"][0]["match_reason"]["exact"] == "asset_id"

        hash_prefix = tool_ok(main, "search_assets", {"query": seeded["boat"]["file_hash"][:16]})
        assert hash_prefix["total"] == 1 and hash_prefix["items"][0]["match_reason"]["exact"] == "asset_id"

        media_zh = tool_ok(main, "search_assets", {"query": "音频"})
        audio_ids = {seeded["clean"]["asset_id"], seeded["vocal"]["asset_id"]}
        assert audio_ids & {i["asset_id"] for i in media_zh["items"]}


def test_phase1_zero_hit_stages_and_usage_meta(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        create_image(main, files, caption="橘猫在窗台晒太阳", tags=["橘猫", "窗台"])
        assert ctx.services.vectors.wait_idle(5.0)

        hf = tool_ok(main, "search_assets", {"query": "橘猫", "tags": ["完全不存在的标签xyz"]})
        validate_schema("search_response.json", hf)
        assert hf["zero_hit_stage"] == "hard_filter_empty" and hf["stage_counts"]["hard_filter_pool"] == 0
        assert "当前筛选条件下没有可选素材" in hf["hint"]

        nc = tool_ok(main, "search_assets", {"query": "量子力学超导粒子对撞机xyz"})
        validate_schema("search_response.json", nc)
        assert nc["zero_hit"] is True
        assert nc["zero_hit_stage"] in {"no_candidate", "admission_rejected"}
        assert set(nc["stage_counts"]) == {
            "hard_filter_pool",
            "tag_route",
            "fulltext_route",
            "text_route",
            "visual_route",
            "fused",
            "admitted",
        }

        listed = tool_ok(main, "search_assets", {"tags": ["橘猫"], "limit": 5})
        assert listed["stage_counts"]["hard_filter_pool"] == listed["total"] == listed["stage_counts"]["admitted"]
        assert listed["zero_hit_stage"] == "none"

        conn = sqlite3.connect(home / "data" / "library.db")
        try:
            meta_raw = conn.execute(
                "SELECT meta_json FROM usage_events WHERE event_type='search' ORDER BY id DESC LIMIT 1"
            ).fetchone()[0]
            meta = json.loads(meta_raw)
        finally:
            conn.close()
        assert meta["filter_summary"]["include_tag_count"] == 1 and "tags" not in meta["filter_summary"]
        assert "橘猫" not in json.dumps(meta["filter_summary"], ensure_ascii=False)
        assert "zero_hit_stage" in meta and isinstance(meta["top_ids"], list)

    broken_home = make_home(tmp_path / "broken")
    with harness(broken_home, encoders=EncoderSet(None, None)) as (ctx, main, files):
        create_image(main, files, data=image_bytes(color=(90, 60, 120)), caption="降级备用资产", tags=["降级备用"])
        assert ctx.services.vectors.wait_idle(2.0)
        res = tool_ok(main, "search_assets", {"query": "完全没有的词zzz"})
        validate_schema("search_response.json", res)
        assert res["zero_hit_stage"] == "vector_not_ready" and "cubby models pull" in res["hint"]


def test_phase1_semantic_score_enrichment_keeps_route_membership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        create_image(main, files, caption="独特标签资产标题", tags=["独特标签xyz"], extra_keywords=[])
        assert ctx.services.vectors.wait_idle(5.0)
        monkeypatch.setattr(LoadedVectors, "top_k", lambda self, *args, **kwargs: [])
        res = tool_ok(main, "search_assets", {"query": "独特标签xyz"})
        assert res["items"], res
        item = res["items"][0]
        assert "tag" in item["match_reason"]["routes"]
        assert "text" not in item["match_reason"]["routes"] and "visual" not in item["match_reason"]["routes"]
        assert item["match_reason"]["text_sim"] is not None


def test_phase1_download_usage_endpoint(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (ctx, main, files):
        asset = create_image(main, files, caption="下载测试图", tags=["下载"])["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        url = f"/api/assets/{asset['asset_id']}/media"

        plain = main.get(f"{url}?variant=original")
        assert plain.status_code == 200
        ranged = main.get(f"{url}?variant=original&download=1", headers={"Range": "bytes=0-9"})
        assert ranged.status_code == 206

        conn = connect(home / "data" / "library.db")
        try:
            assert count_usage_by_asset(conn).get(asset["asset_id"], 0) == 0
        finally:
            conn.close()

        dl = main.get(f"{url}?variant=original&download=1")
        assert dl.status_code == 200
        conn = connect(home / "data" / "library.db")
        try:
            assert count_usage_by_asset(conn)[asset["asset_id"]] == 1
            row = conn.execute(
                "SELECT event_type, actor, meta_json FROM usage_events WHERE event_type='download'"
            ).fetchone()
            assert row[0] == "download" and row[1] == "本机"
            assert json.loads(row[2])["variant"] == "original"
            record_usage(conn, "search", query="q", meta={"total": 0})
            conn.commit()
        finally:
            conn.close()


def test_phase1_contract_descriptions_and_frontend_static() -> None:
    schema = load_schema("search_request.json")
    assert len(schema["properties"]) == 17
    assert schema["properties"]["diversity"]["enum"] == ["off", "light"]
    assert schema["properties"]["diversity"]["default"] == "off"
    assert schema["properties"]["query_variants"]["maxItems"] == 4
    assert schema["properties"]["exclude_terms"]["maxItems"] == 20
    assert schema["properties"]["exclude_asset_ids"]["maxItems"] == 200
    assert schema["properties"]["exclude_asset_ids"]["items"]["pattern"] == "^as_[0-9a-f]{12}$"
    for key, spec in schema["properties"].items():
        assert spec.get("description") and spec.get("examples"), f"{key} 缺少自描述说明或示例"

    assert 'section="guides", names=["ingest"]' in INSTRUCTIONS
    assert 'section="guides", names=["search"]' in INSTRUCTIONS
    contract_tool = _get_contract_tool()
    assert "不含指南正文" in contract_tool["description"]
    search_tool = next(t for t in tool_definitions() if t["name"] == "search_assets")
    desc = search_tool["description"]
    assert "RRF" not in desc and "结构性缺失" not in desc
    assert "zero_hit_stage" in desc and "精确标签名 AND" in desc

    html = Path("cubby_library/static/index.html").read_text(encoding="utf-8")
    for marker in (
        "filterQComposing",
        "compositionstart",
        "compositionend",
        "event.isComposing",
        'mediaUrl(asset.asset_id, "original") + "&download=1"',
        "原文件名匹配",
        "资产编号直达",
    ):
        assert marker in html, marker


def test_d099_particle_and_modality_generic_terms() -> None:
    plan = parse_query_plan("森林里的鸟叫声")
    assert plan.terms == ("森林", "鸟叫声") and "里" not in plan.terms
    cicada = parse_query_plan("城市里的蝉鸣声")
    assert cicada.terms == ("城市", "蝉鸣声")
    rain = parse_query_plan("雨滴打在雨伞上的声音")
    assert "声音" not in rain.terms and "雨滴" in rain.terms
    assert tokenize_query("声音") == ["声音"]


def test_d099_lexical_partial_coverage_requires_semantic_support() -> None:
    row = _scoring_row("as_x", caption="森林小径")
    common: dict[str, Any] = {
        "query_norm": "森林 鸟叫声",
        "terms": ["森林", "鸟叫声"],
        "tag_hit": True,
        "fulltext_hit": True,
        "text_floor": 0.51,
        "visual_floor": 0.44,
    }
    # 部分覆盖 0.5 且语义不达门槛（text=0.43、visual=0.40）：不再豁免
    partial_weak = admission_evidence(row, tags=["森林"], text_score=0.43, visual_score=0.40, **common)
    assert not partial_weak.admitted and partial_weak.matched_by is None

    # 同样部分覆盖但有语义支撑（text=0.55 ≥ 0.51）：词法豁免照常生效
    partial_sem = admission_evidence(row, tags=["森林"], text_score=0.55, visual_score=None, **common)
    assert partial_sem.admitted and partial_sem.matched_by == "tag_coverage"

    # 视觉语义支撑（visual=0.46 ≥ 0.44）同样允许部分词法豁免
    partial_vis = admission_evidence(row, tags=["森林"], text_score=None, visual_score=0.46, **common)
    assert partial_vis.admitted and partial_vis.matched_by == "tag_coverage"

    # 完全覆盖（coverage=1.0）即使无语义分也豁免（保护单字查询与模型不可用降级）
    boat_row = _scoring_row("as_boat", caption="港口小船停靠")
    full_cov = admission_evidence(
        boat_row,
        query_norm="船",
        terms=["船"],
        tags=[],
        tag_hit=False,
        fulltext_hit=True,
        text_score=None,
        visual_score=None,
        text_floor=0.51,
        visual_floor=0.44,
    )
    assert full_cov.admitted and full_cov.matched_by == "fulltext_coverage" and full_cov.fulltext_coverage == 1.0

    # 文件名 field_exact（0.85）不受部分覆盖语义约束
    fn_row = _scoring_row("as_f", caption="无关标题", source_filename="海边_日落.mp4")
    exact_only = admission_evidence(
        fn_row,
        query_norm="海边_日落",
        terms=["海边", "日落"],
        tags=[],
        tag_hit=False,
        fulltext_hit=False,
        text_score=0.1,
        visual_score=None,
        text_floor=0.51,
        visual_floor=0.44,
    )
    assert exact_only.admitted and exact_only.matched_by == "field_exact" and exact_only.exact_field == "filename"
