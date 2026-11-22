"""真实本地数据的完整 pipeline：f = f5 o f4 o f3 o f2 o f1，后端全部替换。

与 run_experiment 的区别仅在数据接入：
    生成/修正后端   -> RuleBased*（读取本地真实 CSV/TXT）
    五模块公式与流程 -> 完全复用，不做任何改动
运行不联网、不调用 LLM，结果对同一本地数据确定性可复现。
"""

from __future__ import annotations

from config import Config, DEFAULT_CONFIG
from core.local_data import LocalDataProvider
from core.metrics import evaluate
from core.module1_agents import build_team
from core.module2_generation import run_module2
from core.module3_argumentation import (build_graph, classify_claims,
                                        iterate_credibility)
from core.module4_revision import run_module4
from core.module5_layout import run_module5
from experiments.mock_data import COMPANIES
from experiments.run_experiment import ExperimentResult
from experiments.rule_backend import (RuleBasedGenerationBackend,
                                      RuleBasedRevisionBackend)


def run_local_pipeline(company, cfg: Config = DEFAULT_CONFIG,
                       provider: LocalDataProvider | None = None
                       ) -> ExperimentResult:
    dp = provider or LocalDataProvider()

    # f1 五角色团队（定义1 权限校验）
    team = build_team(agents_per_role=1)

    # f2 真实数据生成论断并赋 phi0
    claims = run_module2(
        team, company, RuleBasedGenerationBackend(dp), cfg)

    # f3 论辩图 + 可信度迭代 + 达标分类
    graph = build_graph(claims, cfg)
    _phi, iteration_rounds = iterate_credibility(graph, cfg)
    passed, fixed = classify_claims(graph, cfg)
    initial_fixed = len(fixed)

    # f4 定向修正闭环
    revision_out = run_module4(
        graph, fixed, passed, RuleBasedRevisionBackend(dp), cfg)

    # f5 排版 + 评估
    report = run_module5(company, revision_out.passed, revision_out.graph)
    scores = evaluate(revision_out.passed, cfg)

    return ExperimentResult(
        company_code=company.code,
        iteration_rounds=iteration_rounds,
        initial_fixed_count=initial_fixed,
        revisions_used=revision_out.revisions_used,
        final_passed_count=len(revision_out.passed),
        remaining_fixed_count=len(revision_out.fixed),
        scores=scores,
        final_claims=revision_out.passed,
        report=report,
    )


def run_all_companies(cfg: Config = DEFAULT_CONFIG,
                      data_root=None) -> list[ExperimentResult]:
    """对本地 5 家公司逐一运行完整 pipeline。"""
    dp = LocalDataProvider(data_root)
    return [run_local_pipeline(c, cfg, dp) for c in COMPANIES]
