"""词表别名查询改写单元测试（D-092）。"""

from __future__ import annotations

from cubby_library.retrieval.aliases import AliasRewrite, apply_vocabulary_aliases


def test_alias_rewrite_prefers_longest_match_and_applies_all() -> None:
    result = apply_vocabulary_aliases(
        "老房子河边停着一条小木船",
        {"老房子": "老屋", "河边": "小河", "小木船": "乌篷船", "木船": "船"},
    )
    assert result == AliasRewrite(
        query="老屋小河停着一条乌篷船",
        applied={"老房子": "老屋", "河边": "小河", "小木船": "乌篷船"},
    )


def test_alias_rewrite_is_case_insensitive_for_ascii_and_respects_word_boundaries() -> None:
    assert apply_vocabulary_aliases("CAT cat category", {"cat": "猫"}).query == "猫 猫 category"
    assert apply_vocabulary_aliases("vlog 与 Vlog", {"vlog": "视频日志"}).applied == {"vlog": "视频日志"}


def test_alias_rewrite_does_not_rescan_inserted_canonical() -> None:
    # 校验层禁止链式别名；这里直接验证改写器本身也不会对替换结果二次扫描。
    result = apply_vocabulary_aliases("老房子", {"老房子": "老屋", "老屋": "房子"})
    assert result.query == "老屋"
    assert result.applied == {"老房子": "老屋"}


def test_alias_rewrite_preserves_untouched_text_and_deduplicates_applied() -> None:
    result = apply_vocabulary_aliases("  白兔 和 白兔  Vlog ", {"白兔": "兔子"})
    assert result.query == "兔子 和 兔子 Vlog"
    assert result.applied == {"白兔": "兔子"}


def test_alias_rewrite_without_alias_or_query_is_noop() -> None:
    assert apply_vocabulary_aliases("老房子", {}).query == "老房子"
    assert apply_vocabulary_aliases("", {"白兔": "兔子"}).query == ""
    assert apply_vocabulary_aliases("   ", {"白兔": "兔子"}).applied == {}
