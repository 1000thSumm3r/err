"""完整研究方法的实验 pipeline：严格按 f = f5 o f4 o f3 o f2 o f1 串接。

流程与公式对应：
    f1 build_team                 角色/权限/模板/边界（定义1-3）
    f2 run_module2                句级生成 + phi_0（定义4-6）
    f3 build_graph/iterate/classify  论辩图 + 可信度迭代 + 达标分类（定义7-9）
    f4 run_module4                缺陷诊断 + 定向修正闭环（定义10-12）
    f5 run_module5                叙事骨架 + 争议/缺口标注 + 排版（定义13-15）
    evaluate                      系统目标函数（2.6）
伪代码阶段全部使用 mock 后端，结果确定性可复现，不产生真实外部内容。
"""

from __future__ import annotations

from dataclasses import dataclass

from config import Config, DEFAULT_CONFIG
from core.metrics import MetricScores, evaluate
from core.module1_agents import build_team
from core.module2_generation import run_module2
from core.module3_argumentation import (build_graph, classify_claims,
                                        iterate_credibility)
from core.module4_revision import run_module4
from core.module5_layout import LaidReport, run_module5
from experiments.mock_data import (MockGenerationBackend,
                                   MockRevisionBackend)


@dataclass
class ExperimentResult:
    company_code: str
    iteration_rounds: int          # 模块3 可信度迭代轮数
    initial_fixed_count: int       # 修正前未达标论断数
    revisions_used: int            # 实际执行的修正次数
    final_passed_count: int        # 最终达标论断数
    remaining_fixed_count: int     # 达 rho_max 仍未达标数
    scores: MetricScores
    final_claims: list             # 最终进入报告的论断（评估与对比的统一对象）
    report: LaidReport


def run_full_pipeline(company, cfg: Config = DEFAULT_CONFIG) -> ExperimentResult:
    # ---- f1：实例化五角色团队（内含定义1 权限校验）----
    team = build_team(agents_per_role=1)

    # ---- f2：句级生成并赋初始可信度 ----
    claims = run_module2(team, company, MockGenerationBackend(), cfg)

    # ---- f3：论辩图、可信度迭代至收敛、达标分类 ----
    graph = build_graph(claims, cfg)
    _phi, iteration_rounds = iterate_credibility(graph, cfg)
    passed, fixed = classify_claims(graph, cfg)
    initial_fixed = len(fixed)

    # ---- f4：定向修正闭环（三硬约束 + 目标函数）----
    revision_out = run_module4(
        graph, fixed, passed, MockRevisionBackend(), cfg)

    # ---- f5：叙事骨架与排版输出 ----
    report = run_module5(company, revision_out.passed, revision_out.graph)

    # ---- 系统目标函数评估 ----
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
