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
    "tag_coverage": 0.10,
    "text_sim": 0.33,
    "visual_sim": 0.23,
    "bm25_norm": 0.10,
    "field_exact": 0.12,
    "quality": 0.05,
    "freshness": 0.04,
    "usage": 0.03,
}

# 相关度准入门槛：按向量模型分别校准，未列出的模型使用保守默认值（切换模型后应跑评测集复核）。
TEXT_RELEVANCE_FLOORS: dict[str, float] = {"bge-small-zh-v1.5": 0.42}
VISUAL_RELEVANCE_FLOORS: dict[str, float] = {"chinese-clip-vit-b16": 0.40}
DEFAULT_TEXT_RELEVANCE_FLOOR = 0.42
DEFAULT_VISUAL_RELEVANCE_FLOOR = 0.40

FRESHNESS_HALF_LIFE_DAYS = 30.0
TAG_WEIGHT = 1.0
KEYWORD_WEIGHT = 0.5
