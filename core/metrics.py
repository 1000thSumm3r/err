"""篇章级评估指标与系统级目标函数。

对应规约 2.6：
    Fact  事实准确性
    Cons  逻辑一致性
    Cov   内容覆盖率
    max_f  E_mu [alpha_1 Fact + alpha_2 Cons + alpha_3 Cov]
    约束  句级可追溯（iota, Sigma, rho 审计链）
mock 阶段所有指标由结构化论断确定性计算，不依赖人工打分。
"""

from __future__ import annotations

from dataclasses import dataclass

from config import Config
from .data_layer import SOURCE_REGISTRY
from .module5_layout import REQUIRED_DIMENSIONS
from .types import Claim


@dataclass
class MetricScores:
    fact: float
    consistency: float
    coverage: float
    objective: float          # 系统目标值
    traceability: float       # 句级可追溯率（约束①的验收指标）


def fact_accuracy(claims: list[Claim]) -> float:
    """Fact：论断可溯源程度——每条 claim 的前提来源平均权威性，再对全篇取均值。"""
    if not claims:
        return 0.0
    scores = []
    for a in claims:
        if not a.premises:
            scores.append(0.0)
            continue
        scores.append(
            sum(SOURCE_REGISTRY[p.source_id].authority
                for p in a.premises) / len(a.premises)
        )
    return sum(scores) / len(scores)


def logical_consistency(claims: list[Claim]) -> float:
    """Cons：1 - 矛盾论断对惩罚（同议题反极性即矛盾，每对计 2/n 罚分）。"""
    n = len(claims)
    if n < 2:
        return 1.0 if n else 0.0
    contradicting_pairs = 0
    for i, a in enumerate(claims):
        for b in claims[i + 1:]:
            if (a.conclusion.topic == b.conclusion.topic
                    and a.conclusion.polarity == -b.conclusion.polarity
                    and a.conclusion.polarity != 0):
                contradicting_pairs += 1
    return max(0.0, 1.0 - 2.0 * contradicting_pairs / n)


def content_coverage(claims: list[Claim]) -> float:
    """Cov：已覆盖维度数 / 预定义维度数 |D|。"""
    covered = {a.conclusion.topic for a in claims}
    return len(covered & REQUIRED_DIMENSIONS) / len(REQUIRED_DIMENSIONS)


def traceability_rate(claims: list[Claim]) -> float:
    """约束①：携带完整审计链（非空 Sigma 且有 rho 记录）的论断占比。"""
    if not claims:
        return 0.0
    complete = sum(1 for a in claims if a.source_ids and a.debate_round >= 0)
    return complete / len(claims)


def evaluate(claims: list[Claim], cfg: Config) -> MetricScores:
    """计算单篇报告的全部指标与系统目标值。"""
    fact = fact_accuracy(claims)
    cons = logical_consistency(claims)
    cov = content_coverage(claims)
    objective = cfg.A1 * fact + cfg.A2 * cons + cfg.A3 * cov
    return MetricScores(
        fact=fact,
        consistency=cons,
        coverage=cov,
        objective=objective,
        traceability=traceability_rate(claims),
    )
