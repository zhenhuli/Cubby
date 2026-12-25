"""纯视觉弱擦线文本佐证门单元测试（D-104）。"""

from __future__ import annotations

from pathlib import Path

from cubby_library.retrieval.constants import DEFAULT_VISUAL_TEXT_CORROBORATION_FLOOR
from cubby_library.retrieval.features import FeatureInput
from cubby_library.retrieval.gate import (
    admission_evidence,
    admitted_asset_ids,
    visual_text_corroboration_floor,
)
from cubby_library.retrieval.routes import FulltextRouteResult
from cubby_library.services.search_ranking import RankingInputs, rank_query_candidates
from cubby_library.storage.assets import ScoringRow
from cubby_library.storage.db import connect, migrate


def _row(asset_id: str, caption: str = "完全无关的描述文字", media_type: str = "video") -> ScoringRow:
    return ScoringRow(
        asset_id=asset_id,
        media_type=media_type,
        caption=caption,
        description="",
        extra_keywords=[],
        attributes={},
        transcript="",
        preview_key=None,
        created_at="2026-12-01T00:00:00Z",
        source_filename="",
    )


def _ev(
    *,
    text_sim: float | None,
    visual_sim: float | None = 0.45,
    tags: tuple[str, ...] = (),
    terms: tuple[str, ...] = ("目标主体",),
    tag_hit: bool = False,
    fulltext_hit: bool = False,
    media_type: str = "video",
    direct_hit: bool = False,
    neg_terms: tuple[str, ...] = (),
    corroboration_floor: float | None = None,
    strong_floor: float | None = None,
) -> object:
    return admission_evidence(
        _row("as_t", "无关背景文字", media_type),
        query_norm="目标主体画面",
        terms=terms,
        tags=tags,
        tag_hit=tag_hit,
        fulltext_hit=fulltext_hit,
        text_score=text_sim,
        visual_score=visual_sim,
        text_floor=0.51,
        visual_floor=0.44,
        audio_text_floor=0.59,
        neg_terms=neg_terms,
        direct_hit=direct_hit,
        text_corroboration_floor=corroboration_floor,
        strong_visual_floor=strong_floor,
    )


def test_visual_text_corroboration_floor_mapping() -> None:
    from cubby_library.retrieval.gate import visual_strong_relevance_floor

    assert DEFAULT_VISUAL_TEXT_CORROBORATION_FLOOR == 0.40
    assert visual_text_corroboration_floor("bge-small-zh-v1.5") == 0.40
    assert visual_text_corroboration_floor("unknown-model") == DEFAULT_VISUAL_TEXT_CORROBORATION_FLOOR
    assert visual_strong_relevance_floor("chinese-clip-vit-b16") == 0.50
    assert visual_strong_relevance_floor("unknown-vision") == 0.50


def test_visual_only_weak_evidence_rejected_below_corroboration_and_keeps_raw_scores() -> None:
    ev = _ev(text_sim=0.305, visual_sim=0.4458)
    assert ev.admitted is False and ev.matched_by is None
    assert ev.text_sim == 0.305 and ev.visual_sim == 0.4458
    assert ev.negated is False
    d = ev.to_dict()
    assert d["admitted"] is False and d["matched_by"] is None
    assert d["text_sim"] == 0.305 and d["visual_sim"] == 0.4458
    # 弱视觉擦线（低于强视觉线 0.50）且文本低于佐证线时拒绝
    assert _ev(text_sim=0.39, visual_sim=0.49).admitted is False
    # 强视觉命中（>= 0.50）允许跨模态独立准入，不受文本佐证线约束（含纯视觉颜色/外观检索）
    for strong_vs in (0.50, 0.65, 0.92, 1.0):
        ev_strong = _ev(text_sim=0.0, visual_sim=strong_vs)
        assert ev_strong.admitted is True and ev_strong.matched_by == "visual_sim"
    # 文本塔降级（text_sim=None）时强视觉与弱视觉均放行
    assert _ev(text_sim=None, visual_sim=0.45).admitted is True
    # 达到边界值（>= 0.40）但低于文本门槛（< 0.51）时仍可从 visual_sim 准入
    ev_eq = _ev(text_sim=0.40, visual_sim=0.45)
    assert ev_eq.admitted is True and ev_eq.matched_by == "visual_sim"
    ev_ok = _ev(text_sim=0.409, visual_sim=0.44)
    assert ev_ok.admitted is True and ev_ok.matched_by == "visual_sim"


def test_visual_corroboration_skips_nonzero_coverage_degraded_text_and_exemptions() -> None:
    # 非零标签覆盖（tag_cov=0.5 但 tag_hit=False 不走词法豁免）不触发佐证门
    ev_tag = _ev(text_sim=0.30, visual_sim=0.50, tags=("目标主体",), terms=("目标主体", "其他词"), tag_hit=False)
    assert ev_tag.tag_coverage == 0.5 and ev_tag.tag_route_hit is False
    assert ev_tag.admitted is True and ev_tag.matched_by == "visual_sim"
    # 非零全文覆盖（caption 含部分词使 ft_cov=0.5 但 fulltext_hit=False）不触发佐证门
    ev_ft = admission_evidence(
        _row("as_f", caption="目标主体出现过的画面"),
        query_norm="目标主体画面",
        terms=("目标主体", "其他词"),
        tags=(),
        tag_hit=False,
        fulltext_hit=False,
        text_score=0.30,
        visual_score=0.50,
        text_floor=0.51,
        visual_floor=0.44,
    )
    assert ev_ft.fulltext_coverage == 0.5 and ev_ft.admitted is True and ev_ft.matched_by == "visual_sim"
    # 文本塔不可用降级（text_sim=None）时不拦截纯视觉检索
    ev_none = _ev(text_sim=None, visual_sim=0.50)
    assert ev_none.admitted is True and ev_none.matched_by == "visual_sim"
    # 文本本身达标走 text_sim 通道
    ev_text = _ev(text_sim=0.56, visual_sim=0.50)
    assert ev_text.admitted is True and ev_text.matched_by == "text_sim"
    # 直达与精确字段豁免不受文本佐证线限制
    ev_direct = _ev(text_sim=0.10, visual_sim=0.50, direct_hit=True)
    assert ev_direct.admitted is True and ev_direct.matched_by == "field_exact"
    # 音频没有视觉通道，不受视觉佐证门影响
    ev_audio = admission_evidence(
        _row("as_a", caption="无关录音样本", media_type="audio"),
        query_norm="测试音频",
        terms=("测试音频",),
        tags=(),
        tag_hit=False,
        fulltext_hit=False,
        text_score=0.62,
        visual_score=None,
        text_floor=0.51,
        visual_floor=0.44,
        audio_text_floor=0.59,
    )
    assert ev_audio.admitted is True and ev_audio.matched_by == "text_sim"
    # 显式传 0.0 关闭佐证门后旧行为恢复
    ev_off = _ev(text_sim=0.0, visual_sim=0.50, corroboration_floor=0.0)
    assert ev_off.admitted is True and ev_off.matched_by == "visual_sim"
    # 否定阻断优先于一切豁免
    ev_neg = admission_evidence(
        _row("as_n"),
        query_norm="无人声目标",
        terms=("目标",),
        tags=("人声",),
        tag_hit=True,
        fulltext_hit=False,
        text_score=0.80,
        visual_score=0.80,
        text_floor=0.51,
        visual_floor=0.44,
        neg_terms=("人声",),
        direct_hit=True,
        text_corroboration_floor=0.0,
    )
    assert ev_neg.negated is True and ev_neg.admitted is False


def test_admitted_asset_ids_applies_same_corroboration_gate() -> None:
    rows = [_row("as_weak"), _row("as_good")]
    admitted = admitted_asset_ids(
        rows,
        query_norm="完全无关的词",
        terms=("完全无关词",),
        tags_map={},
        tag_ids=(),
        fulltext_ids=(),
        text_scores={"as_weak": 0.30, "as_good": 0.41},
        visual_scores={"as_weak": 0.45, "as_good": 0.45},
        text_floor=0.51,
        visual_floor=0.44,
    )
    assert admitted == {"as_good"}


def test_rejected_visual_candidate_falls_back_to_weak_items_in_ranking(tmp_path: Path) -> None:
    db = tmp_path / "rank.db"
    migrate(db)
    conn = connect(db)
    try:
        rows = {
            "as_w": _row("as_w", caption="无关内容甲"),
            "as_x": _row("as_x", caption="无关内容乙"),
        }
        inputs = RankingInputs(
            query_norm="陌生意向词",
            terms=("陌生意向词",),
            sort="relevance",
            fused={"as_w": 0.03, "as_x": 0.02},
            tag_ids=(),
            fulltext_result=FulltextRouteResult((), {}, {}),
            text_scores={"as_w": 0.35, "as_x": 0.38},
            visual_scores={"as_w": 0.49, "as_x": 0.46},
            notes=[],
            text_model="bge-small-zh-v1.5",
            image_model="chinese-clip-vit-b16",
        )
        ordered, _p, diag, weak = rank_query_candidates(conn, rows, {}, inputs, explain=True)
        # 两者 text_sim < 0.40 均无词法，被拒入主结果；visual_sim >= 0.42 进 weak_items 弱参考
        assert ordered == [] and diag is not None
        assert diag["admitted_count"] == 0
        assert diag["candidates"]["as_w"]["gate"]["admitted"] is False
        assert diag["candidates"]["as_w"]["gate"]["visual_sim"] == 0.49
        # 弱参考按 max(text_sim, visual_sim) 降序，as_w(0.49) 在 as_x(0.46) 前
        assert [r.asset_id for r in weak] == ["as_w", "as_x"]
    finally:
        conn.close()


def test_unused_feature_input_import_guard() -> None:
    # 确保 FeatureInput 未被误改默认签名（向后兼容哨兵）
    assert "tag_cov_override" in FeatureInput.__dataclass_fields__
