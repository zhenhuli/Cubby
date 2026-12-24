"""中文自然语言查询切词与词法锚点单元测试（docs/05 §3.1）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cubby_library.retrieval.routes import fulltext_route_index, parse_query_plan, tokenize_query
from cubby_library.storage.asset_terms import load_query_lexicon
from cubby_library.storage.assets import get_asset_row, insert_fts_row
from cubby_library.storage.db import connect, migrate, utc_now_iso


def test_parse_query_plan_non_overlap_and_phrase_separation() -> None:
    lexicon = ("城市", "旅游", "敲击", "笔记本电脑", "键盘", "打字声", "窗台", "橘猫")
    plan = parse_query_plan("适合城市旅游vlog的视频素材", lexicon)
    assert list(plan.terms) == ["城市", "旅游", "vlog"]
    assert "城市旅游" in plan.phrases
    assert "适合城市旅游" not in plan.terms and "的视频素材" not in plan.terms
    assert tokenize_query("敲击笔记本电脑键盘的打字声", lexicon) == [
        "敲击",
        "笔记本电脑",
        "键盘",
        "打字声",
    ]
    assert tokenize_query("窗台上的橘猫", lexicon) == ["窗台", "上", "橘猫"]
    neg_plan = parse_query_plan("无人声的背景音乐", ("背景音乐", "人声"))
    assert neg_plan.terms == ("背景音乐",) and neg_plan.neg_terms == ("人声",)
    assert tokenize_query("船") == ["船"]


def test_tokenize_query_falls_back_to_stable_chunks_for_unknown_cjk() -> None:
    assert tokenize_query("老式打字机的敲击声", ["敲击"]) == ["老式", "打字机", "敲击", "声"]
    assert tokenize_query("窗台上的橘猫") == ["窗台上", "橘猫"]
    assert tokenize_query("给海边旅行视频配的轻快背景音乐", ["海边", "旅行", "轻快"]) == [
        "给",
        "海边",
        "旅行",
        "轻快",
        "背景",
        "音乐",
    ]
    assert tokenize_query(" 海边，日落 晚霞；海边 ") == ["海边", "日落", "晚霞"]
    assert tokenize_query("   ") == []


def test_tokenize_query_caps_terms_and_ignores_non_cjk_lexicon_entries() -> None:
    lexicon = ["vlog配乐", chr(0x4E00), chr(0x4E00) + chr(0x4E01)]
    terms = tokenize_query("".join(chr(0x4E00 + index) for index in range(80)), lexicon)
    assert len(terms) == 32
    assert terms[0] == chr(0x4E00) + chr(0x4E01)
    assert all(len(term) == 2 for term in terms)
    assert "vlog配乐" not in terms


def test_load_query_lexicon_reads_matching_tags_and_keywords(tmp_path: Path) -> None:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        stamp = utc_now_iso()
        conn.execute(
            "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, caption, extra_keywords_json, "
            "status, created_at, updated_at) VALUES(?, ?, ?, 'image', ?, ?, 'active', ?, ?)",
            (
                "as_aaaaaaaaaaaa",
                "images/2026/12/as_aaaaaaaaaaaa.png",
                "a" * 64,
                "窗台上的橘猫",
                '["窗台", "vlog配乐"]',
                stamp,
                stamp,
            ),
        )
        conn.execute(
            "INSERT INTO asset_tags(asset_id, tag, created_at) VALUES(?, ?, ?)",
            ("as_aaaaaaaaaaaa", "橘猫", stamp),
        )
        conn.commit()
        assert set(load_query_lexicon(conn, "窗台上的橘猫")) == {"窗台", "橘猫"}
        assert load_query_lexicon(conn, "森林里的鸟叫声") == ()
        assert load_query_lexicon(conn, "") == ()
    finally:
        conn.close()


def test_short_fulltext_terms_match_description_and_transcript(tmp_path: Any) -> None:
    db_path = tmp_path / "library.db"
    migrate(db_path)
    conn = connect(db_path)
    try:
        stamp = utc_now_iso()
        conn.execute(
            "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, caption, description, transcript, "
            "status, created_at, updated_at) VALUES(?, ?, ?, 'image', ?, ?, ?, 'active', ?, ?)",
            (
                "as_cccccccccccc",
                "images/2026/12/as_cccccccccccc.png",
                "c" * 64,
                "静物画面",
                "琥珀色玻璃瓶放在木桌上",
                "旁白提到雨伞",
                stamp,
                stamp,
            ),
        )
        row = get_asset_row(conn, "as_cccccccccccc")
        assert row is not None
        insert_fts_row(conn, row, [])
        conn.commit()
        result = fulltext_route_index(conn, None, ["琥珀", "璃瓶"], k=5)
        assert result.ids == ("as_cccccccccccc",)
        assert fulltext_route_index(conn, None, ["雨伞"], k=5).ids == ("as_cccccccccccc",)
        assert fulltext_route_index(conn, None, ["琥珀"], k=5).ids == ("as_cccccccccccc",)
    finally:
        conn.close()
