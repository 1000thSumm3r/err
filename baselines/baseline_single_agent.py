"""Baseline 1：单智能体一次性生成（single-agent one-shot）。

对照逻辑：一个智能体拿到全部数据（权限并集），整篇报告一次生成，
无句级分解（定义4）、无论辩图（定义7-8）、无定向修正（定义10-12）。
mock 实现：复用同一批议题占位，但剥离前提与数据源（无句级审计链），
矛盾论断原样保留，从而在统一指标下暴露 Fact/Cons/可追溯性的差距。
"""

from __future__ import annotations

from config import Config
from core.types import Claim
from experiments.mock_data import MockGenerationBackend


def run_baseline1(company, cfg: Config) -> list[Claim]:
    """返回一次性生成、未经任何消解的粗粒度论断。"""
    raw = MockGenerationBackend().generate_claims(team=None, company=company)
    one_shot: list[Claim] = []
    for a in raw:
        # 一次性生成：无前提结构、无支撑数据源、无审计链 -> 可追溯性与事实分归零
        one_shot.append(Claim(
            claim_id=a.claim_id,
            agent_id="single_agent",
            premises=[],
            conclusion=a.conclusion,
            claim_type=a.claim_type,
            source_ids=[],
            methods=[],
            debate_round=0,
            phi0=0.0,
            phi=0.0,
        ))
    return one_shot
