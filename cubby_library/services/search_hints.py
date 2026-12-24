"""检索公开零命中阶段、阶段计数、提示文案与用量摘要（docs/05 §3.6，D-098）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

HARD_FILTER_EMPTY_HINT = "当前筛选条件下没有可选素材（候选池为 0）：请减少筛选标签、放宽媒体类型/分类/时长条件后重试"
VECTOR_NOT_READY_HINT = (
    "未命中：向量模型不可用，当前仅靠标签与全文检索；可补齐模型（cubby models pull）或换个关键词后重试"
)
NO_CANDIDATE_HINT = "未召回到候选素材：可换个关键词、用同义词或尝试文件名/标签词重试"
ADMISSION_REJECTED_WEAK_HINT = "未找到精确匹配；以下为弱相关参考，可核对素材、补充描述或换个说法后重试"
ADMISSION_REJECTED_HINT = "有相似候选但相关度未达正常门槛：可补充更具体的主体/场景词，或换同义说法重试"


def resolve_zero_hit_stage(total: int, hard_filter_pool: int, notes: Sequence[str], fused_count: int) -> str:
    """按硬过滤池 → 向量可用性 → 融合候选 → 门槛拒绝顺序判定零命中阶段。"""
    if total > 0:
        return "none"
    if hard_filter_pool == 0:
        return "hard_filter_empty"
    if "vector: unavailable" in notes and "visual: unavailable" in notes:
        return "vector_not_ready"
    if fused_count == 0:
        return "no_candidate"
    return "admission_rejected"


def query_stage_counts(
    *,
    hard_filter_pool: int,
    tag_route: int,
    fulltext_route: int,
    text_route: int,
    visual_route: int,
    fused: int,
    admitted: int,
) -> dict[str, int]:
    """非空查询的 7 阶段计数。"""
    return {
        "hard_filter_pool": max(0, int(hard_filter_pool)),
        "tag_route": max(0, int(tag_route)),
        "fulltext_route": max(0, int(fulltext_route)),
        "text_route": max(0, int(text_route)),
        "visual_route": max(0, int(visual_route)),
        "fused": max(0, int(fused)),
        "admitted": max(0, int(admitted)),
    }


def empty_stage_counts(total: int) -> dict[str, int]:
    """空查询列表：admitted = hard_filter_pool = total，其余召回计数为 0。"""
    return query_stage_counts(
        hard_filter_pool=total,
        tag_route=0,
        fulltext_route=0,
        text_route=0,
        visual_route=0,
        fused=0,
        admitted=total,
    )


def _unavailable_notes(notes: Sequence[str]) -> list[str]:
    """只把向量可用性降级说明视为“语义检索不可用”（LTR 回退等非向量说明不触发补模型提示）。"""
    return [note for note in notes if note in ("vector: unavailable", "visual: unavailable")]


def _degraded_suffix(notes: Sequence[str]) -> str:
    unavailable = _unavailable_notes(notes)
    if len(unavailable) == 2:
        return "（向量模型不可用，当前仅使用标签与全文检索）"
    if unavailable:
        return f"（部分语义检索不可用：{'、'.join(unavailable)}）"
    return ""


def build_search_hint(
    *,
    total: int,
    zero_hit_stage: str,
    notes: Sequence[str],
    weak_count: int = 0,
    has_explicit_filter: bool = False,
) -> str:
    """按真实 zero_hit_stage 生成提示，避免所有零命中都无差别建议放宽过滤。"""
    unavailable = _unavailable_notes(notes)
    both = len(unavailable) == 2
    if total > 0:
        if both:
            return "已使用标签与全文检索；向量模型当前不可用，补齐模型后可用语义检索（cubby models pull）"
        if unavailable:
            return f"部分语义检索不可用（{'、'.join(unavailable)}）；补齐模型后可用完整四路检索（cubby models pull）"
        return ""
    if zero_hit_stage == "hard_filter_empty":
        return HARD_FILTER_EMPTY_HINT
    if zero_hit_stage == "vector_not_ready":
        return VECTOR_NOT_READY_HINT
    if zero_hit_stage == "no_candidate":
        return NO_CANDIDATE_HINT
    if zero_hit_stage == "admission_rejected":
        if weak_count > 0:
            filter_note = "（当前已应用显式筛选条件，可核对是否过滤过严）" if has_explicit_filter else ""
            return ADMISSION_REJECTED_WEAK_HINT + filter_note + _degraded_suffix(notes)
        return ADMISSION_REJECTED_HINT + ("" if both else _degraded_suffix(notes))
    return "未找到匹配资产：可检查查询词或换个关键词后重试"


def has_explicit_filter(filters: Mapping[str, Any]) -> bool:
    """是否存在非默认的显式筛选条件（用于区分放宽过滤是否有意义）。"""
    if filters.get("status", "active") != "active":
        return True
    for key in ("media_type", "category", "owner", "batch_id", "duration_min", "duration_max"):
        if filters.get(key) is not None:
            return True
    return bool(
        filters.get("tags")
        or filters.get("exclude_tags")
        or filters.get("exclude_asset_ids")
        or filters.get("exclude_terms")
    )


def build_filter_summary(filters: Mapping[str, Any]) -> dict[str, Any]:
    """非敏感过滤摘要：不记录具体标签文本，只记非默认媒体/分类/状态与数量/时长布尔。"""
    summary: dict[str, Any] = {}
    for key in ("media_type", "category"):
        if filters.get(key) is not None:
            summary[key] = str(filters[key])
    if filters.get("status", "active") != "active":
        summary["status"] = str(filters["status"])
    summary["include_tag_count"] = len(filters.get("tags") or ())
    summary["exclude_tag_count"] = len(filters.get("exclude_tags") or ())
    summary["has_duration_filter"] = filters.get("duration_min") is not None or filters.get("duration_max") is not None
    return summary


def build_search_usage_meta(
    *,
    total: int,
    empty_query: bool,
    zero_hit_stage: str,
    items: Sequence[Mapping[str, Any]],
    filters: Mapping[str, Any],
) -> dict[str, Any]:
    """search 用量事件 meta（供后续离线查询意图分析与下载/点击特征使用）。"""
    top_ids = [str(item["asset_id"]) for item in items[:10] if "asset_id" in item]
    return {
        "total": int(total),
        "empty_query": bool(empty_query),
        "zero_hit_stage": zero_hit_stage,
        "top_ids": top_ids,
        "filter_summary": build_filter_summary(filters),
    }
