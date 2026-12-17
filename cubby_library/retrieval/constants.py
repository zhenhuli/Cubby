"""检索召回/融合/重排的唯一常量源（docs/05 §3；调参前须跑评测集）。"""

from __future__ import annotations

ROUTE_K = 200
RRF_K = 60
ROUTE_NAMES: tuple[str, ...] = ("tag", "fulltext", "text", "visual")
ROUTE_WEIGHTS: dict[str, float] = {
    "tag": 1.0,
    "fulltext": 1.0,
    "text": 1.0,
    "visual": 1.0,
}

RERANK_WEIGHTS: dict[str, float] = {
    "tag_coverage": 0.24,
    "text_sim": 0.22,
    "visual_sim": 0.16,
    "bm25_norm": 0.14,
    "field_exact": 0.12,
    "quality": 0.05,
    "freshness": 0.04,
    "usage": 0.03,
}

FRESHNESS_HALF_LIFE_DAYS = 30.0
TAG_WEIGHT = 1.0
KEYWORD_WEIGHT = 0.5
