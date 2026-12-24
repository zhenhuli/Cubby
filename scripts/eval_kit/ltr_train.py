"""纯 numpy LTR 训练、PU 样本标签/权重、簇隔离分折与 tau/lambda 选择（D-100，零新增依赖）。

确定性约定：
- 簇分折、超参候选扫描顺序、梯度下降初始化与迭代次数全部固定，不使用随机初始化；
- 正例查询中未标注候选一律返回 None（不参训），杜绝把潜在相关素材当负例；
- 阈值 tau 只在内层 OOF（折外预测）上选取，测试折标签与概率绝不参与超参选择。
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from cubby_library.retrieval.ltr import LTR_FEATURE_DIM, LtrParams
from cubby_library.retrieval.routes import parse_query_plan
from scripts.eval_kit.dataset import QueryCase

DEFAULT_LAMBDAS: tuple[float, ...] = (0.01, 0.1, 1.0)
TAU_MIN = 0.30
TAU_MAX = 0.85
TAU_STEPS = 56
TAU_STEP = 0.01


def tau_candidates() -> list[float]:
    return [round(TAU_MIN + idx * TAU_STEP, 2) for idx in range(TAU_STEPS)]


def is_negative_case(case: QueryCase) -> bool:
    return case.difficulty == "negative" or bool(case.zero_hit)


def cluster_key_for_case(case: QueryCase, lexicon: Sequence[str] = ()) -> str:
    """正例按目标素材引用聚簇（同素材改写同折），负例按核心否定词项聚簇（近似主体同折）。"""
    if is_negative_case(case):
        plan = parse_query_plan(case.query, lexicon=lexicon)
        if plan.terms:
            return "neg-terms:" + json.dumps(sorted(plan.terms), ensure_ascii=False)
        return "neg-q:" + case.query.strip().casefold()
    must = sorted(str(item) for item in case.must_hit)
    should = sorted(str(item) for item in case.should_hit)
    if must:
        return "pos-must:" + ",".join(must)
    if should:
        return "pos-should:" + ",".join(should)
    return "pos-case:" + case.case_id


def fold_index(cluster_key: str, *, folds: int = 5, salt: str = "ltr-fold-v1:") -> int:
    if folds <= 0:
        raise ValueError("折数 folds 必须为正整数")
    digest = hashlib.sha256((salt + cluster_key).encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % folds


def assign_case_folds(cases: Sequence[QueryCase], lexicon: Sequence[str] = (), *, folds: int = 5) -> dict[str, int]:
    result: dict[str, int] = {}
    for case in cases:
        key = cluster_key_for_case(case, lexicon)
        result[case.case_id] = fold_index(key, folds=folds)
    return result


@dataclass(frozen=True)
class ExpectedSets:
    positive: frozenset[str]
    must_not: frozenset[str]
    judged_pool: frozenset[str]
    is_negative: bool


def _resolve_all(refs: Sequence[str], resolve_id: Callable[[str], str | None]) -> frozenset[str]:
    out = {resolved for ref in refs if (resolved := resolve_id(str(ref))) is not None}
    return frozenset(out)


def build_expected_sets(case: QueryCase, resolve_id: Callable[[str], str | None]) -> ExpectedSets:
    raw_grades = case.relevance_grades or ()
    grade_items = raw_grades.items() if isinstance(raw_grades, Mapping) else raw_grades
    grades_pos = [str(ref) for ref, grade in grade_items if int(grade) > 0]
    return ExpectedSets(
        positive=_resolve_all([*case.must_hit, *case.should_hit, *grades_pos], resolve_id),
        must_not=_resolve_all(case.must_not, resolve_id),
        judged_pool=_resolve_all(case.judged_pool or (), resolve_id),
        is_negative=is_negative_case(case),
    )


def relevance_label_for(asset_id: str, exp: ExpectedSets) -> int | None:
    """PU 标签：1=明确相关；0=负例候选/must_not/judged_pool 非相关；None=未标注（不参训）。"""
    if exp.is_negative:
        if asset_id in exp.positive:
            raise ValueError(f"负例期望内出现相关引用：{asset_id}")
        return 0
    if asset_id in exp.positive:
        return 1
    if asset_id in exp.must_not:
        return 0
    if exp.judged_pool and asset_id in exp.judged_pool:
        return 0
    return None


@dataclass(frozen=True)
class TrainInstance:
    case_id: str
    cluster_key: str
    asset_id: str
    features: tuple[float, ...]
    label: int
    governed: bool
    is_negative_case: bool


def build_train_instances(
    case: QueryCase,
    candidates: Mapping[str, Mapping[str, object]],
    exp: ExpectedSets,
    lexicon: Sequence[str] = (),
    *,
    pool_k: int = 50,
) -> list[TrainInstance]:
    """从融合候选诊断构造训练实例：RRF Top pool_k 优先，再补融合池内金标引用 ID。

    governed=False 的候选（否定阻断或 field_exact 直通）由规则边界处理，不参与 tau 阈值选取，
    但仍保留在列表中供调用方核对标签一致性；标签为 None 的未标注实例直接丢弃。
    """
    cluster = cluster_key_for_case(case, lexicon)
    ranked_by_rrf = sorted(
        candidates.keys(),
        key=lambda aid: (-float(candidates[aid].get("rrf_score", 0.0)), aid),
    )
    pool_ids = ranked_by_rrf[: max(0, int(pool_k))]
    in_pool = set(pool_ids)
    extra_gold = sorted((exp.positive | exp.must_not) & set(candidates.keys()) - in_pool)
    ordered_ids = [*pool_ids, *extra_gold]
    instances: list[TrainInstance] = []
    for asset_id in ordered_ids:
        label = relevance_label_for(asset_id, exp)
        if label is None:
            continue
        entry = candidates[asset_id]
        raw_feats = entry.get("ltr_features")
        gate = entry.get("gate")
        if not isinstance(raw_feats, (list, tuple)) or not isinstance(gate, Mapping):
            raise ValueError(f"候选诊断缺少 LTR 特征或 gate：{case.case_id}/{asset_id}")
        feats = tuple(float(v) for v in raw_feats)
        if len(feats) != LTR_FEATURE_DIM:
            raise ValueError(f"特征维度必须为 {LTR_FEATURE_DIM}：{asset_id} 为 {len(feats)}")
        negated = bool(gate.get("negated"))
        # 采集在 LTR 探针模式下进行，线上 decide_ltr_evidence 已将 direct_hit/field_exact 直通标为 field_exact
        matched = gate.get("matched_by")
        governed = (not negated) and (matched != "field_exact")
        instances.append(
            TrainInstance(
                case_id=case.case_id,
                cluster_key=cluster,
                asset_id=asset_id,
                features=feats,
                label=label,
                governed=governed,
                is_negative_case=exp.is_negative,
            )
        )
    return instances


def compute_instance_weights(instances: Sequence[TrainInstance]) -> list[float]:
    """按查询内正负各自总权重归一（缺一侧则该侧为 0），再做全局正负类别均衡，最后缩放到总和为实例数。"""
    by_case: dict[str, list[int]] = defaultdict(list)
    for idx, inst in enumerate(instances):
        by_case[inst.case_id].append(idx)
    raw = [0.0] * len(instances)
    for indices in by_case.values():
        pos_idx = [i for i in indices if instances[i].label == 1]
        neg_idx = [i for i in indices if instances[i].label == 0]
        for i in pos_idx:
            raw[i] = 1.0 / len(pos_idx)
        for i in neg_idx:
            raw[i] = 1.0 / len(neg_idx)
    pos_sum = sum(raw[i] for i, inst in enumerate(instances) if inst.label == 1)
    neg_sum = sum(raw[i] for i, inst in enumerate(instances) if inst.label == 0)
    if pos_sum > 0 and neg_sum > 0:
        for i, inst in enumerate(instances):
            raw[i] *= (0.5 / pos_sum) if inst.label == 1 else (0.5 / neg_sum)
    total = sum(raw)
    if total <= 0:
        raise ValueError("训练实例权重总和为 0（需至少包含一个正例或负例实例）")
    scale = len(instances) / total
    return [value * scale for value in raw]


def _check_training_inputs(
    features: Sequence[Sequence[float]], labels: Sequence[int], weights: Sequence[float]
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    if not features or len(features) != len(labels) or len(features) != len(weights):
        raise ValueError("features/labels/weights 长度必须一致且非空")
    if any(len(row) != LTR_FEATURE_DIM for row in features):
        raise ValueError(f"每行特征必须为 {LTR_FEATURE_DIM} 维")
    x = np.asarray(features, dtype=np.float64)
    y = np.asarray(labels, dtype=np.float64)
    w = np.asarray(weights, dtype=np.float64)
    if not bool(np.all(np.isfinite(x))) or not bool(np.all(np.isfinite(w))) or bool(np.any(w < 0)):
        raise ValueError("特征/权重含非法数值")
    w_sum = float(w.sum())
    if w_sum <= 0:
        raise ValueError("样本权重总和必须大于 0")
    return x, y, w / w_sum


def train_logreg(
    features: Sequence[Sequence[float]],
    labels: Sequence[int],
    weights: Sequence[float],
    *,
    lambda_reg: float,
    lr: float = 0.5,
    max_iter: int = 800,
    tol: float = 1e-7,
) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...], float, int]:
    """纯 numpy 全批量梯度下降训练 L2 逻辑回归；返回 (mean, scale, weights, bias, iterations)。

    目标函数：J = Σ sw_i * CE_i + (lambda_reg / (2*N)) * ||beta||^2（偏置 b 不做 L2 惩罚）；
    sw 已归一化和为 1，N 为实例数，使 lambda 不随样本量膨胀。零初始化、固定 lr/步数、梯度范数 < tol 提前停。
    """
    x, y, sw = _check_training_inputs(features, labels, weights)
    if lambda_reg < 0:
        raise ValueError("lambda_reg 不能为负数")
    if lr <= 0:
        raise ValueError("lr 必须为正数")
    n = x.shape[0]
    mean = x.mean(axis=0)
    scale = np.maximum(x.std(axis=0, ddof=0), 1e-6)
    z = (x - mean) / scale
    beta = np.zeros(LTR_FEATURE_DIM, dtype=np.float64)
    bias = 0.0
    lam_over_n = float(lambda_reg) / float(n)
    # L2 项使 Hessian 增加 lam_over_n：步长限制在 min(lr, 0.9/(1+lam_over_n)) 保证二次项强收缩不发散；
    # 默认 lambda∈{0.01,0.1,1} 且 N 充足时 lam_over_n 很小，step_lr 恒等于 lr，正常训练行为不变。
    step_lr = min(float(lr), 0.9 / (1.0 + lam_over_n))
    iterations = 0
    for step in range(1, max_iter + 1):
        iterations = step
        logits = np.clip(z @ beta + bias, -40.0, 40.0)
        probs = 1.0 / (1.0 + np.exp(-logits))
        residual = (probs - y) * sw
        grad_beta = z.T @ residual + lam_over_n * beta
        grad_bias = float(residual.sum())
        grad_norm = math.sqrt(float(grad_beta @ grad_beta) + grad_bias * grad_bias)
        if not math.isfinite(grad_norm):
            raise ValueError("逻辑回归训练梯度发散（非有限梯度）")
        if grad_norm < tol:
            break
        beta = beta - step_lr * grad_beta
        bias = bias - step_lr * grad_bias
    return (
        tuple(float(v) for v in mean),
        tuple(float(v) for v in scale),
        tuple(float(v) for v in beta),
        float(bias),
        iterations,
    )


def predict_probs(params_without_tau: LtrParams, features: Sequence[Sequence[float]]) -> list[float]:
    return [params_without_tau.score(row) for row in features]


@dataclass(frozen=True)
class TauSelection:
    tau: float
    negative_violation: bool
    pos_recall: float
    neg_failed_cases: int


def select_tau(probs: Sequence[float], instances: Sequence[TrainInstance]) -> TauSelection:
    """只在 governed 实例上扫 tau∈[0.30,0.85]（步长 0.01）：

    - 优先选择负例零误报（无任何 governed 负例实例 p>=tau 的负例查询 case）的 tau 中最大正例实例召回者，
      召回并列取较小 tau；
    - 若无零误报 tau，取负例误报查询数最少的组中最大（最保守）tau，并标 negative_violation=True。
    """
    if len(probs) != len(instances):
        raise ValueError("probs 与 instances 长度不一致")
    gov = [(float(p), inst) for p, inst in zip(probs, instances, strict=True) if inst.governed]
    if not gov:
        return TauSelection(tau=0.5, negative_violation=False, pos_recall=0.0, neg_failed_cases=0)
    pos_total = sum(1 for _p, inst in gov if inst.label == 1)
    all_neg_cases = {inst.case_id for _p, inst in gov if inst.is_negative_case}

    best_clean: tuple[float, float, float] | None = None
    clean_choice: TauSelection | None = None
    best_dirty: tuple[int, float] | None = None
    dirty_choice: TauSelection | None = None
    for tau in tau_candidates():
        passed_pos = sum(1 for p, inst in gov if inst.label == 1 and p >= tau)
        failed_cases = {inst.case_id for p, inst in gov if inst.is_negative_case and inst.label == 0 and p >= tau}
        recall = passed_pos / pos_total if pos_total else 0.0
        neg_count = len(failed_cases)
        if not all_neg_cases:
            neg_count = 0
        if neg_count == 0:
            key = (recall, -tau)
            if best_clean is None or key > best_clean:
                best_clean = key
                clean_choice = TauSelection(tau, False, recall, 0)
        dirty_key = (-neg_count, tau)
        if best_dirty is None or dirty_key > best_dirty:
            best_dirty = dirty_key
            dirty_choice = TauSelection(tau, True, recall, neg_count)
    if clean_choice is not None:
        return clean_choice
    assert dirty_choice is not None
    return dirty_choice


def _score_lambda_triplet(choice: TauSelection, lam: float) -> tuple[bool, float, float]:
    return (not choice.negative_violation, round(choice.pos_recall, 12), -lam)


def _params_from_trained(
    trained: tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...], float, int], tau: float
) -> LtrParams:
    mean, scale, beta, bias, _iters = trained
    return LtrParams(mean=mean, scale=scale, weights=beta, bias=bias, tau=tau)


def _inner_fold_for(instance: TrainInstance) -> int:
    return fold_index(instance.cluster_key, folds=3, salt="ltr-inner-v1:")


def _fit_single_lambda(
    instances: Sequence[TrainInstance], weights: Sequence[float], lam: float, present_folds: list[int]
) -> tuple[TauSelection, list[float], int]:
    oof_probs = [0.0] * len(instances)
    covered = [False] * len(instances)
    max_iters = 0
    for fold in present_folds:
        train_idx = [i for i, inst in enumerate(instances) if _inner_fold_for(inst) != fold]
        val_idx = [i for i, inst in enumerate(instances) if _inner_fold_for(inst) == fold]
        if not train_idx or not val_idx:
            continue
        sub_feats = [instances[i].features for i in train_idx]
        sub_labels = [instances[i].label for i in train_idx]
        sub_w = [weights[i] for i in train_idx]
        mean, scale, beta, bias, iters = train_logreg(sub_feats, sub_labels, sub_w, lambda_reg=lam)
        max_iters = max(max_iters, iters)
        params = LtrParams(mean, scale, beta, bias, 0.5)
        for i in val_idx:
            oof_probs[i] = params.score(instances[i].features)
            covered[i] = True
    eval_idx = [i for i, flag in enumerate(covered) if flag]
    if not eval_idx:
        raise ValueError("内层交叉验证没有可用折外样本")
    eval_insts = [instances[i] for i in eval_idx]
    eval_probs = [oof_probs[i] for i in eval_idx]
    return select_tau(eval_probs, eval_insts), eval_probs, max_iters


def fit_fold_model(
    train_instances: Sequence[TrainInstance], *, lambdas: Sequence[float] = DEFAULT_LAMBDAS
) -> tuple[LtrParams, dict[str, object]]:
    """在训练池上用簇隔离 inner 3 折选择 lambda_reg 与 tau，再用全部训练池重训模型。"""
    if not train_instances:
        raise ValueError("fit_fold_model 需要非空训练实例")
    weights = compute_instance_weights(train_instances)
    present_folds = sorted({_inner_fold_for(inst) for inst in train_instances})
    if len(present_folds) < 2:
        mean, scale, beta, bias, iters = train_logreg(
            [i.features for i in train_instances],
            [i.label for i in train_instances],
            weights,
            lambda_reg=0.1,
        )
        params = LtrParams(mean, scale, beta, bias, 0.5)
        probs = predict_probs(params, [i.features for i in train_instances])
        sel = select_tau(probs, train_instances)
        final_tau = min(0.99, max(0.01, sel.tau))
        return (
            LtrParams(mean, scale, beta, bias, final_tau),
            {
                "lambda_reg": 0.1,
                "tau": final_tau,
                "inner_oof_negative_violation": sel.negative_violation,
                "inner_oof_pos_recall": round(sel.pos_recall, 6),
                "inner_fold_fallback": True,
                "iterations": iters,
                "n_instances": len(train_instances),
            },
        )

    scored_choices: list[tuple[tuple[bool, float, float], float, TauSelection]] = []
    for lam in lambdas:
        sel, _probs, _iters = _fit_single_lambda(train_instances, weights, float(lam), present_folds)
        scored_choices.append((_score_lambda_triplet(sel, float(lam)), float(lam), sel))
    scored_choices.sort(key=lambda item: item[0], reverse=True)
    best_score, best_lam, best_sel = scored_choices[0]
    mean, scale, beta, bias, iters = train_logreg(
        [i.features for i in train_instances],
        [i.label for i in train_instances],
        weights,
        lambda_reg=best_lam,
    )
    final_tau = min(0.99, max(0.01, best_sel.tau))
    return (
        LtrParams(mean, scale, beta, bias, final_tau),
        {
            "lambda_reg": best_lam,
            "tau": final_tau,
            "inner_oof_negative_violation": best_sel.negative_violation,
            "inner_oof_pos_recall": round(best_sel.pos_recall, 6),
            "inner_oof_neg_failed_cases": best_sel.neg_failed_cases,
            "inner_score": list(best_score),
            "iterations": iters,
            "n_instances": len(train_instances),
            "n_positive_instances": sum(1 for i in train_instances if i.label == 1),
            "n_negative_instances": sum(1 for i in train_instances if i.label == 0),
        },
    )


def aggregate_outer_hyperparams(outer_lambdas: Sequence[float], outer_taus: Sequence[float]) -> tuple[float, float]:
    """外层折超参汇总：lambda 取众数（并列取小），tau 取中位数（限制在 (0,1) 内）。"""
    if not outer_lambdas or not outer_taus or len(outer_lambdas) != len(outer_taus):
        raise ValueError("outer_lambdas 与 outer_taus 必须非空且等长")
    counts = Counter(outer_lambdas)
    best_lam = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    sorted_taus = sorted(outer_taus)
    mid = len(sorted_taus) // 2
    tau_med = sorted_taus[mid] if len(sorted_taus) % 2 == 1 else 0.5 * (sorted_taus[mid - 1] + sorted_taus[mid])
    return float(best_lam), min(0.99, max(0.01, round(float(tau_med), 4)))
