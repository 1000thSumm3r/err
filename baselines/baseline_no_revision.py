"""Baseline 2：多智能体句级生成 + 论辩迭代，但不做定向修正（消融）。

对照逻辑：完整执行模块一至模块三（f1-f3），跳过模块四 f4，
未达标论断 A_fix 直接丢弃，不进入模块五。
用于隔离并量化"定义10-12 定向修正"对 Fact/Cov/目标值的边际贡献。
"""

from __future__ import annotations

from config import Config
from core.module1_agents import build_team
from core.module2_generation import run_module2
from core.module3_argumentation import (build_graph, classify_claims,
                                        iterate_credibility)
from core.types import Claim
from experiments.mock_data import MockGenerationBackend


def run_baseline2(company, cfg: Config) -> list[Claim]:
    """返回无论辩修正情况下、仅由达标论断构成的输出。"""
    team = build_team(agents_per_role=1)
    claims = run_module2(team, company, MockGenerationBackend(), cfg)

    graph = build_graph(claims, cfg)
    iterate_credibility(graph, cfg)
    passed, _fixed = classify_claims(graph, cfg)   # 未达标直接丢弃，不修正
    return passed
