"""模块一 f1：智能体角色差异化与数据权限分配。

对应规约 2.1：
    角色集合 R = {r_fin, r_mkt, r_news, r_mgmt, r_risk}，K=5
    pi: AG -> R                 角色指派映射
    定义1  P_r                  数据权限（实现在 data_layer.PERMISSIONS）
    定义2  T_r: P_r x H -> A*   专用分析模板
    定义3  B_r, out(ag) subset B_pi(ag)  输出边界
模块一输出实例化并校验过的智能体团队；论断的实际生成在模块二。
"""

from __future__ import annotations

from dataclasses import dataclass

from .data_layer import PERMISSIONS, check_permission_diversity
from .types import ClaimType, Role


# ---------------------------------------------------------------- 定义2：模板 T_r

@dataclass(frozen=True)
class AnalysisTemplate:
    """T_r 的占位实现：规定该角色关注的议题、方法与句子结构。

    H（历史研报结构先验）在正式版中由研报拆解结果注入；
    伪代码阶段以 topic 白名单与方法论标签占位。
    """
    role: Role
    allowed_topics: frozenset[str]        # 该角色可产出的议题（对应 A* 的结构约束）
    methods: frozenset[str]               # 方法论标签（M 集合来源）
    allowed_claim_types: frozenset[ClaimType]


# 议题命名与 data_layer/实验 mock 保持一致；每角色模板不重叠，支撑定义3 边界。
TEMPLATES: dict[Role, AnalysisTemplate] = {
    Role.FIN: AnalysisTemplate(
        Role.FIN,
        frozenset({"REVENUE_GROWTH", "PROFIT_QUALITY", "DUPONT", "CASHFLOW"}),
        frozenset({"dupont", "vertical_compare", "cashflow_analysis"}),
        frozenset({ClaimType.FACT, ClaimType.DIR}),
    ),
    Role.MKT: AnalysisTemplate(
        Role.MKT,
        frozenset({"PRICE_MOVE", "VALUATION", "PEER_COMPARE", "BENCHMARK"}),
        frozenset({"event_study", "valuation", "peer_compare"}),
        frozenset({ClaimType.FACT, ClaimType.DIR}),
    ),
    Role.NEWS: AnalysisTemplate(
        Role.NEWS,
        # REVENUE_GROWTH：新闻角色可就营收相关事件表态，与财务角色形成同议题论辩
        frozenset({"EVENT_IMPACT", "CAUSAL_CHAIN", "SENTIMENT",
                   "REVENUE_GROWTH"}),
        frozenset({"event_study", "causal_chain", "cross_validate"}),
        frozenset({ClaimType.DIR, ClaimType.ATTR}),
    ),
    Role.MGMT: AnalysisTemplate(
        Role.MGMT,
        frozenset({"MDA_STRATEGY", "PATENT_RD", "THIRD_PARTY_VIEW"}),
        frozenset({"mda_compare", "patent_analysis"}),
        frozenset({ClaimType.FACT, ClaimType.ATTR}),
    ),
    Role.RISK: AnalysisTemplate(
        Role.RISK,
        frozenset({"RISK_MATRIX", "RISK_EVENT", "RISK_FORECAST"}),
        frozenset({"risk_matrix", "risk_quantification"}),
        frozenset({ClaimType.FACT, ClaimType.DIR, ClaimType.ATTR}),
    ),
}


# ---------------------------------------------------------------- 定义3：输出边界 B_r

@dataclass(frozen=True)
class OutputBoundary:
    """B_r：角色只能产出边界内的议题与论断类型。"""
    role: Role
    topics: frozenset[str]
    claim_types: frozenset[ClaimType]

    def contains(self, topic: str, claim_type: ClaimType) -> bool:
        """判定 out(ag) 是否落在 B_r 内。"""
        return topic in self.topics and claim_type in self.claim_types


BOUNDARIES: dict[Role, OutputBoundary] = {
    r: OutputBoundary(r, TEMPLATES[r].allowed_topics,
                      TEMPLATES[r].allowed_claim_types)
    for r in Role
}


# ---------------------------------------------------------------- 智能体与团队

@dataclass
class Agent:
    """单个智能体 ag：携带角色、权限 P_pi(ag)、模板与输出边界。"""
    agent_id: str
    role: Role

    @property
    def permission(self) -> frozenset[str]:
        return PERMISSIONS[self.role]

    @property
    def template(self) -> AnalysisTemplate:
        return TEMPLATES[self.role]

    @property
    def boundary(self) -> OutputBoundary:
        return BOUNDARIES[self.role]


@dataclass
class AgentTeam:
    """AG 集合；role_assignment 即 pi: AG -> R。"""
    agents: list[Agent]

    def role_assignment(self, agent_id: str) -> Role:
        """pi(ag)。"""
        for ag in self.agents:
            if ag.agent_id == agent_id:
                return ag.role
        raise KeyError(agent_id)

    def by_role(self, role: Role) -> list[Agent]:
        return [ag for ag in self.agents if ag.role == role]


def build_team(agents_per_role: int = 1) -> AgentTeam:
    """f1 的实例化步骤：按 K=5 构建 N=5*agents_per_role 个智能体并校验。

    校验内容：定义1 权限多样性（互不相同/互不包含）；失败抛错，禁止进入模块二。
    """
    assert agents_per_role >= 1
    if not check_permission_diversity(PERMISSIONS):
        raise ValueError("定义1 校验失败：角色权限存在相同或包含关系")

    agents = [
        Agent(f"{role.value}_{idx}", role)
        for role in Role
        for idx in range(agents_per_role)
    ]
    return AgentTeam(agents)
