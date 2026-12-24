"""纯 numpy LTR+Platt 排序器运行时：固定特征顺序、特征抽取、参数校验加载与 sigmoid 打分（D-100）。

零第三方依赖（只用标准库 math/json/pathlib），不加载 sklearn/scipy；
线上推理、离线训练与交叉验证共用 extract_ltr_features，防止训练-服务特征偏差。
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from cubby_library.retrieval import constants as retr_constants

LTR_FEATURE_NAMES: tuple[str, ...] = (
    "text_sim",
    "view_max_sim",
    "view_mean_sim",
    "visual_sim",
    "tag_coverage",
    "fulltext_coverage",
    "bm25_norm",
    "field_exact",
    "has_tag_route",
    "has_fulltext_route",
    "text_missing",
    "visual_missing",
    "tag_full_cov",
    "fulltext_full_cov",
    "is_audio",
    "terms_norm",
)
LTR_FEATURE_DIM = len(LTR_FEATURE_NAMES)
LTR_PARAMS_FILENAME = "ltr_params.json"
LTR_PARAMS_SCHEMA_VERSION = 1
LTR_FALLBACK_NOTE = "ranker: fallback_rule"
MAX_ABS_LOGIT = 40.0

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class LtrParams:
    mean: tuple[float, ...]
    scale: tuple[float, ...]
    weights: tuple[float, ...]
    bias: float
    tau: float

    def score(self, features: Sequence[float]) -> float:
        if len(features) != len(self.weights) or len(features) != LTR_FEATURE_DIM:
            raise ValueError(f"LTR 特征维度必须为 {LTR_FEATURE_DIM}，实际 {len(features)}")
        logit = self.bias
        for index, raw in enumerate(features):
            value = float(raw)
            z = (value - self.mean[index]) / self.scale[index]
            logit += self.weights[index] * z
        if logit > MAX_ABS_LOGIT:
            logit = MAX_ABS_LOGIT
        elif logit < -MAX_ABS_LOGIT:
            logit = -MAX_ABS_LOGIT
        return 1.0 / (1.0 + math.exp(-logit))


def _float_feature(value: float | None, default: float = 0.0) -> float:
    return float(value) if value is not None else default


def _view_aggregates(text_sim: float, view_scores_per_matrix: Sequence[float] | None) -> tuple[float, float]:
    if view_scores_per_matrix is None:
        return text_sim, text_sim
    scores = [float(item) for item in view_scores_per_matrix]
    if not scores:
        return text_sim, 0.0
    return max(scores), sum(scores) / len(scores)


def extract_ltr_features(
    *,
    text_sim: float | None,
    view_scores_per_matrix: Sequence[float] | None,
    visual_sim: float | None,
    tag_cov: float,
    fulltext_cov: float,
    bm25_norm: float | None,
    field_exact: float,
    tag_route_hit: bool,
    fulltext_route_hit: bool,
    text_missing: bool,
    visual_missing: bool,
    is_audio: bool,
    terms_count: int,
) -> tuple[float, ...]:
    """按 LTR_FEATURE_NAMES 固定顺序返回 16 维原始特征（未标准化，标准化在 LtrParams.score 内做）。

    view_scores_per_matrix：每个已加载非空文本视图矩阵对该候选的分数（候选不在该矩阵则传 0.0），
    分母固定为该列表长度，避免“缺向量反而均值更高”；传 None 表示未提供视图矩阵信息（退化为 text_sim）。
    """
    t = _float_feature(text_sim)
    v_max, v_mean = _view_aggregates(t, view_scores_per_matrix)
    full_tag = 1.0 if (terms_count > 0 and tag_cov >= 1.0 - 1e-9) else 0.0
    full_ft = 1.0 if (terms_count > 0 and fulltext_cov >= 1.0 - 1e-9) else 0.0
    terms_norm = min(max(int(terms_count), 0), 32) / 8.0
    return (
        t,
        v_max,
        v_mean,
        _float_feature(visual_sim),
        float(tag_cov),
        float(fulltext_cov),
        _float_feature(bm25_norm),
        float(field_exact),
        1.0 if tag_route_hit else 0.0,
        1.0 if fulltext_route_hit else 0.0,
        1.0 if text_missing else 0.0,
        1.0 if visual_missing else 0.0,
        full_tag,
        full_ft,
        1.0 if is_audio else 0.0,
        terms_norm,
    )


def _check_float_list(raw: object, field: str, *, positive: bool = False) -> tuple[float, ...]:
    if not isinstance(raw, list) or len(raw) != LTR_FEATURE_DIM:
        raise ValueError(f"{field} 必须是长度为 {LTR_FEATURE_DIM} 的数组")
    out: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{field} 含非数值元素")
        val = float(item)
        if not math.isfinite(val) or (positive and val <= 0.0):
            raise ValueError(f"{field} 含非有限或非正值")
        out.append(val)
    return tuple(out)


def _check_number(raw: object, field: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{field} 必须是数值")
    val = float(raw)
    if not math.isfinite(val):
        raise ValueError(f"{field} 必须是有限数值")
    return val


def parse_ltr_params(raw: object) -> LtrParams:
    """严格解析 LTR 参数 JSON 对象；任何字段问题抛 ValueError。"""
    if not isinstance(raw, dict):
        raise ValueError("LTR 参数顶层必须是 JSON 对象")
    schema_version = raw.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != LTR_PARAMS_SCHEMA_VERSION:
        raise ValueError(f"LTR schema_version 必须为 {LTR_PARAMS_SCHEMA_VERSION}")
    feature_names = raw.get("feature_names")
    if not isinstance(feature_names, list) or feature_names != list(LTR_FEATURE_NAMES):
        raise ValueError("LTR feature_names 与代码 LTR_FEATURE_NAMES 不一致")
    mean = _check_float_list(raw.get("mean"), "mean")
    scale = _check_float_list(raw.get("scale"), "scale", positive=True)
    weights = _check_float_list(raw.get("weights"), "weights")
    bias = _check_number(raw.get("bias"), "bias")
    tau = _check_number(raw.get("tau"), "tau")
    if not (0.0 < tau < 1.0):
        raise ValueError("LTR tau 必须在 (0, 1) 开区间内")
    if not isinstance(raw.get("training"), dict):
        raise ValueError("LTR training 必须是对象")
    return LtrParams(mean=mean, scale=scale, weights=weights, bias=bias, tau=tau)


def params_to_dict(params: LtrParams, training: dict[str, Any] | None = None) -> dict[str, Any]:
    """把 LtrParams 序列化为规范 JSON 对象（训练脚本与测试共用）。"""
    return {
        "schema_version": LTR_PARAMS_SCHEMA_VERSION,
        "feature_names": list(LTR_FEATURE_NAMES),
        "mean": list(params.mean),
        "scale": list(params.scale),
        "weights": list(params.weights),
        "bias": params.bias,
        "tau": params.tau,
        "training": training if training is not None else {},
    }


def _default_params_path() -> Path:
    return Path(__file__).with_name(LTR_PARAMS_FILENAME)


@lru_cache(maxsize=8)
def _load_cached(path_text: str) -> LtrParams | None:
    path = Path(path_text)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return parse_ltr_params(raw)
    except (OSError, ValueError) as exc:
        _LOG.warning("LTR 参数不可用，回退规则栈（%s）", exc)
        return None


def load_ltr_params(path: Path | None = None) -> LtrParams | None:
    """加载并缓存 LTR 参数；文件缺失、损坏或字段不合法时返回 None（由调用方回退规则栈并写 notes）。"""
    target = path if path is not None else _default_params_path()
    return _load_cached(str(target))


def clear_ltr_cache() -> None:
    """清空参数缓存（测试或离线 CV 每折切换参数时使用）。"""
    _load_cached.cache_clear()


def resolve_ltr_params_for_request(
    mode_override: str | None = None,
    params_override: LtrParams | None = None,
) -> tuple[str, LtrParams | None, str | None]:
    """解析当前生效排序器；LTR 请求但参数不可用时返回 ('rule', None, LTR_FALLBACK_NOTE)。"""
    mode = retr_constants.DEFAULT_RANKER_MODE if mode_override is None else mode_override
    if mode != "ltr":
        return "rule", None, None
    params = load_ltr_params() if params_override is None else params_override
    if params is None:
        return "rule", None, LTR_FALLBACK_NOTE
    return "ltr", params, None
