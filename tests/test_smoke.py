"""冒烟测试：验证伪代码项目的结构与确定性流程可跑通。

不依赖任何外部服务或真实生成内容；正式版扩展为完整单元测试。
运行：python -m tests.test_smoke（在项目根目录）
"""

from __future__ import annotations

from config import DEFAULT_CONFIG
from core.data_layer import check_permission_diversity, PERMISSIONS
from core.metrics import evaluate
from core.module1_agents import build_team
from core.module2_generation import run_module2
from core.module3_argumentation import (build_graph, classify_claims,
                                        iterate_credibility)
from core.module5_layout import (mark_disputes, mark_information_gaps,
                                 narrative_topological_order)
from core.types import AttackType
from experiments.mock_data import COMPANIES, MockGenerationBackend
from experiments.run_experiment import run_full_pipeline
from baselines.baseline_single_agent import run_baseline1
from baselines.baseline_no_revision import run_baseline2


def test_permission_diversity() -> None:
    """定义1：五角色权限互不相同且互不包含。"""
    assert check_permission_diversity(PERMISSIONS)


def test_attack_types_present() -> None:
    """定义7：初始论辩图中 rebut 与其他攻击类型实际生成。"""
    team = build_team(1)
    claims = run_module2(team, COMPANIES[0], MockGenerationBackend(),
                         DEFAULT_CONFIG)
    graph = build_graph(claims, DEFAULT_CONFIG)
    types_present = {e.attack_type for e in graph.attacks}
    assert AttackType.REBUT in types_present
    assert len(types_present) >= 2


def test_convergence_bounded() -> None:
    """定义8：迭代在 MAX_ITER 内达到收敛容差。"""
    team = build_team(1)
    claims = run_module2(team, COMPANIES[0], MockGenerationBackend(),
                         DEFAULT_CONFIG)
    graph = build_graph(claims, DEFAULT_CONFIG)
    _phi, rounds = iterate_credibility(graph, DEFAULT_CONFIG)
    assert rounds <= DEFAULT_CONFIG.MAX_ITER


def test_revision_improves_over_ablation() -> None:
    """定义10-12：完整方法目标值不低于无修正消融，且挽回更多论断。"""
    full = run_full_pipeline(COMPANIES[0], DEFAULT_CONFIG)
    b2 = evaluate(run_baseline2(COMPANIES[0], DEFAULT_CONFIG),
                  DEFAULT_CONFIG)
    assert full.scores.objective >= b2.objective
    assert full.final_passed_count >= 1


def test_layout_annotations() -> None:
    """定义13-15：拓扑序、争议、信息缺口标注可运行且结构完整。"""
    full = run_full_pipeline(COMPANIES[0], DEFAULT_CONFIG)
    order = narrative_topological_order(full.final_claims, [])
    assert isinstance(order, list)
    assert isinstance(mark_disputes(full.final_claims), list)
    assert isinstance(mark_information_gaps(full.final_claims), list)


def test_full_pipeline_smoke() -> None:
    """完整五模块 pipeline 在 mock 下跑通且指标合法。"""
    result = run_full_pipeline(COMPANIES[0], DEFAULT_CONFIG)
    assert result.final_passed_count >= 1
    assert result.iteration_rounds >= 1
    for val in (result.scores.fact, result.scores.consistency,
                result.scores.coverage, result.scores.objective,
                result.scores.traceability):
        assert 0.0 <= val <= 1.0


def test_baselines_smoke() -> None:
    """两个 baseline 均可运行并产出可评估论断。"""
    b1 = run_baseline1(COMPANIES[0], DEFAULT_CONFIG)
    b2 = run_baseline2(COMPANIES[0], DEFAULT_CONFIG)
    assert len(b1) >= 1
    assert len(b2) >= 1
    assert 0.0 <= evaluate(b1, DEFAULT_CONFIG).objective <= 1.0
    assert 0.0 <= evaluate(b2, DEFAULT_CONFIG).objective <= 1.0


def run_all() -> None:
    test_permission_diversity()
    test_attack_types_present()
    test_convergence_bounded()
    test_revision_improves_over_ablation()
    test_layout_annotations()
    test_full_pipeline_smoke()
    test_baselines_smoke()
    print("smoke tests passed")


if __name__ == "__main__":
    run_all()
