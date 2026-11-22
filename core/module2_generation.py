"""模块二 f2：句子级生成与初始可信度量化。

对应规约 2.2：
    定义4  句级分解：每个单元为"前提集 P(a) + 结论 gamma(a)"
    定义5  论断八元组 a = (iota, alpha, P, gamma, tau, Sigma, M, rho)
    定义6  phi_0(a) = S(a)^W_S * R(a)^W_R * I(a)^W_I
           三个分量的可计算形式（P0 定义）在本文件真实实现。
伪代码阶段：生成动作为 Mock 后端，输出结构化占位论断，不产生真实文本。
"""

from __future__ import annotations

from typing import Protocol

from config import Config
from .data_layer import PERMISSIONS, SOURCE_REGISTRY
from .module1_agents import AgentTeam
from .types import Claim, Role


# ---------------------------------------------------------------- 生成后端接口

class GenerationBackend(Protocol):
    """LLM 生成接口：正式版接入基座模型，mock 版返回预设占位论断。"""

    def generate_claims(self, team: AgentTeam, company) -> list[Claim]:
        """各智能体按 T_r 与权限数据生成句级论断（rho=0）。"""
        ...


# ---------------------------------------------------------------- 定义6：三个分量

def source_authority(premise_source_id: str) -> float:
    """au(p)：前提依据数据源的权威性分层函数取值。"""
    return SOURCE_REGISTRY[premise_source_id].authority


def trace_quality(claim: Claim) -> float:
    """S(a) = (1/|P(a)|) * sum_{p in P(a)} au(p)。"""
    if not claim.premises:
        return 0.0
    return sum(source_authority(p.source_id) for p in claim.premises) / len(claim.premises)


def reasoning_validity(claim: Claim, cfg: Config) -> float:
    """R(a) = 0.5 + 0.5 * min(1, |P(a)| / k_max)。"""
    return 0.5 + 0.5 * min(1.0, len(claim.premises) / cfg.K_MAX)


def info_independence(claim: Claim, all_claims: list[Claim], cfg: Config) -> float:
    """I(a) = 0.5*min(1, |Sigma(a)|/2)
                + 0.5*|{ag' != alpha(a): supports(ag', gamma(a))}| / (|R|-1)。

    supports(ag', gamma(a))：另一角色存在与 a 同议题、同极性的结论；
    每个角色最多计一次，分母 |R|-1 = 4。
    """
    source_term = 0.5 * min(1.0, len(claim.source_ids) / 2.0)

    supporting_roles: set[Role] = set()
    for other in all_claims:
        if other.agent_id == claim.agent_id:
            continue
        if (other.conclusion.topic == claim.conclusion.topic
                and other.conclusion.polarity == claim.conclusion.polarity
                and claim.conclusion.polarity != 0):
            supporting_roles.add(other.role)
    independence_term = 0.5 * len(supporting_roles) / (len(Role) - 1)
    return source_term + independence_term


def initial_credibility(claim: Claim, all_claims: list[Claim],
                        cfg: Config) -> float:
    """定义6：phi_0 = S^W_S * R^W_R * I^W_I（加权几何平均）。

    硬约束：任一分量为 0 则 phi_0 = 0（乘法"缺一不可"语义）。
    """
    s = trace_quality(claim)
    r = reasoning_validity(claim, cfg)
    i = info_independence(claim, all_claims, cfg)
    if s <= 0.0 or r <= 0.0 or i <= 0.0:
        return 0.0
    return (s ** cfg.W_S) * (r ** cfg.W_R) * (i ** cfg.W_I)


# ---------------------------------------------------------------- f2 主步骤

def run_module2(team: AgentTeam, company, backend: GenerationBackend,
                cfg: Config) -> list[Claim]:
    """生成句级论断并为每条赋初始可信度 phi0，同时初始化 phi=phi0。"""
    claims = backend.generate_claims(team, company)

    # 定义3 边界校验 + 定义1 权限一致性：越界或引用权限外数据源的论断
    # 直接判 phi0=0（后续模块自然淘汰/修正）。
    for claim in claims:
        role = team.role_assignment(claim.agent_id)
        boundary = team.by_role(role)[0].boundary
        out_of_boundary = not boundary.contains(
            claim.conclusion.topic, claim.claim_type)
        out_of_permission = not set(claim.source_ids).issubset(
            PERMISSIONS[role])
        if out_of_boundary or out_of_permission:
            claim.phi0 = 0.0
            claim.phi = 0.0
            continue
        phi0 = initial_credibility(claim, claims, cfg)
        claim.phi0 = phi0
        claim.phi = phi0
    return claims
