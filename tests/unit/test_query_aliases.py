"""词表别名查询侧加法扩展单元测试（D-102：原词保留 + 规范词补充）。"""

from __future__ import annotations

from cubby_library.retrieval.aliases import AliasExpansion, expand_vocabulary_aliases


def test_alias_expansion_keeps_original_and_collects_canonicals_by_longest_match() -> None:
    result = expand_vocabulary_aliases(
        "老房子河边停着一条小木船",
        {"老房子": "老屋", "河边": "小河", "小木船": "乌篷船", "木船": "船"},
    )
    assert result == AliasExpansion(
        query="老房子河边停着一条小木船",
        canonical_variants=("老屋", "小河", "乌篷船"),
        applied={"老房子": "老屋", "河边": "小河", "小木船": "乌篷船"},
    )


def test_alias_expansion_case_insensitive_ascii_boundaries_keep_original_case() -> None:
    cat_result = expand_vocabulary_aliases("CAT cat category", {"cat": "猫"})
    assert cat_result.query == "CAT cat category"
    assert cat_result.canonical_variants == ("猫",)
    assert cat_result.applied == {"cat": "猫"}

    vlog_result = expand_vocabulary_aliases("vlog 与 Vlog", {"vlog": "视频日志"})
    assert vlog_result.query == "vlog 与 Vlog"
    assert vlog_result.applied == {"vlog": "视频日志"}
    assert vlog_result.canonical_variants == ("视频日志",)


def test_alias_expansion_does_not_rescan_inserted_canonical() -> None:
    result = expand_vocabulary_aliases("老房子", {"老房子": "老屋", "老屋": "房子"})
    assert result.query == "老房子"
    assert result.canonical_variants == ("老屋",)
    assert result.applied == {"老房子": "老屋"}


def test_alias_expansion_deduplicates_canonical_and_records_dict_order() -> None:
    result = expand_vocabulary_aliases("  白兔 和 白兔  Vlog ", {"白兔": "兔子", "Vlog": "视频日志"})
    assert result.query == "白兔 和 白兔 Vlog"
    assert result.canonical_variants == ("兔子", "视频日志")
    assert list(result.applied.keys()) == ["白兔", "vlog"]


def test_alias_expansion_skips_identity_or_invalid_pairs_and_noop_on_empty() -> None:
    assert expand_vocabulary_aliases("橘猫", {"橘猫": "橘猫"}) == AliasExpansion("橘猫", (), {})
    assert expand_vocabulary_aliases("测试", {"": "规范词", "测试": "测试"}) == AliasExpansion("测试", (), {})
    assert expand_vocabulary_aliases("老房子", {}) == AliasExpansion("老房子", (), {})
    assert expand_vocabulary_aliases("", {"白兔": "兔子"}) == AliasExpansion("", (), {})
    blank = expand_vocabulary_aliases("   ", {"白兔": "兔子"})
    assert blank.query == "" and blank.canonical_variants == () and blank.applied == {}


def test_alias_expansion_canonical_equal_to_full_query_is_filtered() -> None:
    result = expand_vocabulary_aliases("cat", {"kitty": "cat", "cat": "猫咪"})
    assert result.query == "cat"
    # cat→猫咪 命中规范词 猫咪；别名 kitty 未出现
    assert result.canonical_variants == ("猫咪",)
