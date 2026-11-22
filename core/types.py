"""核心数据结构：严格对应规约文档的符号与定义5 论断八元组。

映射关系：
    Company / DataSource      1.1 中 C（公司集合）、S（数据源全集）
    Claim                     定义5：a = (iota, alpha, P, gamma, tau, Sigma, M, rho)
    AttackEdge / SupportEdge  定义7：R_att（带类型标签）、R_sup
    ArgumentGraph             定义7：G = (A, R_att, R_sup)
    Conclusion                gamma(a) 的结构化占位：不写真实文本，只存议题与极性，
                              以满足"伪代码阶段不生成实际内容"的要求。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# ---------------------------------------------------------------- 枚举

class Layer(Enum):
    """信息分层 L0-L4（对应数据收集方案的五层）。"""
    L0 = "L0"   # 官方原始披露：财报、公告、受监管财务库
    L1 = "L1"   # 市场数据：股价、指数、估值
    L2 = "L2"   # 行业与宏观参照
    L3 = "L3"   # 非结构化：新闻、券商研报
    L4 = "L4"   # 替代/验证数据：工商、专利、产业链


class Role(Enum):
    """角色集合 R，K=5。"""
    FIN = "fin"     # 财务分析 r_fin
    MKT = "mkt"     # 市场分析 r_mkt
    NEWS = "news"   # 新闻事件 r_news
    MGMT = "mgmt"   # 管理与发展 r_mgmt
    RISK = "risk"   # 风险分析 r_risk


class ClaimType(Enum):
    """tau(a)：论断类型。"""
    FACT = "fact"   # 事实性
    DIR = "dir"     # 方向性
    ATTR = "attr"   # 归因性


class AttackType(Enum):
    """K = {undercut, rebut, undermine}。"""
    UNDERCUT = "undercut"     # u：攻击前提
    REBUT = "rebut"           # r：攻击结论
    UNDERMINE = "undermine"   # m：攻击推理链


class DefectType(Enum):
    """定义10：d(a) 缺陷根源。"""
    SRC = "src"                       # 前提质量差
    INFER = "infer"                   # 推理跳跃
    UNVER = "unver"                   # 缺乏独立验证
    REBUT_MISSED = "rebut_missed"     # 未考虑反方观点


# ---------------------------------------------------------------- 数据/公司

@dataclass(frozen=True)
class DataSource:
    """S 中的一个数据源；authority 即权威性分层函数 au(.) 的取值载体。"""
    source_id: str            # 数据源唯一标识
    layer: Layer              # 所属分层
    authority: float          # au in [0,1]，层级越高（L0）权威值越大

    def __post_init__(self) -> None:
        assert 0.0 <= self.authority <= 1.0


@dataclass(frozen=True)
class Company:
    """C 中的一个目标公司 c。"""
    code: str                 # 证券代码
    name: str                 # 公司简称
    industry: str             # 申万行业归属


@dataclass(frozen=True)
class Premise:
    """P(a) 中的前提命题 p：结构化占位，不存真实文本。"""
    premise_id: str
    source_id: str            # 该前提依据的数据源（用于 au(p) 与 undercut 判定）
    value: Optional[float] = None   # 数值型占位（如指标值）
    # 具体证据键：标识"同一条证据"（如 'cninfo:营业收入:2025'）。
    # 抽象 source_id 只表示渠道，多个不同论断共享渠道不构成证据冲突；
    # undercut 须依据 evidence_key 的同一性。mock 占位论断不带此键（None）。
    evidence_key: Optional[str] = None


@dataclass(frozen=True)
class Conclusion:
    """gamma(a)：结论命题的结构化占位（议题 ID + 极性 + 强度）。

    极性 polarity: +1 正向 / -1 反向 / 0 中性；
    两个结论"直接矛盾"（rebut 条件）定义为 topic 相同且极性相反。
    """
    topic: str
    polarity: int
    strength: float = 0.0

    def __post_init__(self) -> None:
        assert self.polarity in (-1, 0, 1)


# ---------------------------------------------------------------- 论断八元组

@dataclass
class Claim:
    """定义5：论断八元组 a = (iota, alpha, P, gamma, tau, Sigma, M, rho)。

    字段一一对应：
        iota  -> claim_id      唯一标识
        alpha -> agent_id      产出智能体
        P     -> premises      前提命题集
        gamma -> conclusion    结论命题
        tau   -> claim_type    论断类型
        Sigma -> source_ids    支撑数据源集
        M     -> methods       方法论标签集
        rho   -> debate_round  辩论轮次
    phi0 / phi 为可信度缓存（定义6 初值、定义8 迭代当前值），不属于八元组。
    """
    claim_id: int                          # iota
    agent_id: str                          # alpha
    premises: list[Premise]                # P
    conclusion: Conclusion                 # gamma
    claim_type: ClaimType                  # tau
    source_ids: list[str]                  # Sigma
    methods: list[str]                     # M
    debate_round: int = 0                  # rho
    phi0: float = 0.0                      # 初始可信度缓存
    phi: float = 0.0                       # 迭代可信度缓存

    @property
    def role(self) -> Role:
        """智能体命名约定：agent_id = '{role}_{idx}'，据此还原角色。"""
        return Role(self.agent_id.split("_")[0])


# ---------------------------------------------------------------- 论辩图

@dataclass(frozen=True)
class AttackEdge:
    """R_att 中的元素 (b, a, k)，并携带攻击强度 AS(b->a)。"""
    attacker_id: int            # b
    target_id: int              # a
    attack_type: AttackType     # k in K
    strength: float             # AS(b -> a) in [0,1]


@dataclass(frozen=True)
class SupportEdge:
    """R_sup 中的元素（定义13 叙事骨架的拓扑依据）。"""
    supporter_id: int
    supported_id: int


@dataclass
class ArgumentGraph:
    """定义7：G = (A, R_att, R_sup)。"""
    claims: list[Claim] = field(default_factory=list)
    attacks: list[AttackEdge] = field(default_factory=list)
    supports: list[SupportEdge] = field(default_factory=list)

    # ---- 便捷查询 ----
    def claim_by_id(self, claim_id: int) -> Claim:
        for a in self.claims:
            if a.claim_id == claim_id:
                return a
        raise KeyError(f"claim {claim_id} not in graph")

    def attacks_into(self, claim_id: int) -> list[AttackEdge]:
        """返回所有 b -> a（a=claim_id）的攻击边。"""
        return [e for e in self.attacks if e.target_id == claim_id]

    def replace_claim(self, old_id: int, new_claim: Claim) -> None:
        """定义12：A <- A \\ {a} U {a'}；边的重连在 module4 中完成。"""
        self.claims = [new_claim if c.claim_id == old_id else c
                       for c in self.claims]
