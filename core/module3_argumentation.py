"""模块三 f3：Dung 论辩框架下的攻击关系构建与可信度迭代。

对应规约 2.3：
    定义7  G = (A, R_att, R_sup)，R_att subset A x A x K
           rebut / undercut / undermine 三类攻击的生成条件
    定义8  phi^(t+1)(a) = phi_0(a) * (1 - min(1, sum_{b->a} g(phi^t(b)) AS(b->a)))
           收敛判定 max_a |phi^(t+1) - phi^t| < epsilon
    定义9  A_pass = {a: phi^inf(a) >= theta}，A_fix = A \\ A_pass
攻击判定在 mock 阶段为确定性规则；AS 与 g 的具体形式为 P0 补全项，
此处给出与文档约束（值域、单调性）一致的占位实现。
"""

from __future__ import annotations

from dataclasses import dataclass

from config import Config
from .types import (AttackEdge, AttackType, Claim, ArgumentGraph,
                    SupportEdge)


# ---------------------------------------------------------------- 定义8：g 与 AS

def saturation(phi: float, cfg: Config) -> float:
    """g: [0,1] -> [0, 0.5]，单调不减的占位实现：g(x) = min(G_CAP, G_SLOPE x)。"""
    return min(cfg.G_CAP, cfg.G_SLOPE * phi)


def attack_strength(attacker: Claim, attack_type: AttackType,
                    cfg: Config) -> float:
    """AS(b -> a) in [0,1]：类型系数与攻击者初始可信度的组合（系数集中于 config）。"""
    base = {
        AttackType.REBUT: cfg.AS_REBUT,
        AttackType.UNDERCUT: cfg.AS_UNDERCUT,
        AttackType.UNDERMINE: cfg.AS_UNDERMINE,
    }[attack_type]
    return max(0.0, min(1.0, base * (0.5 + 0.5 * attacker.phi0)))


# ---------------------------------------------------------------- 定义7：攻击构建

@dataclass
class AttackBuilder:
    """按定义7 的三类条件扫描论断对，生成带类型标签的攻击边。"""
    cfg: Config

    def _is_rebut(self, attacker: Claim, target: Claim) -> bool:
        """rebut：gamma(b) == not gamma(a)，即同议题、极性相反。"""
        return (attacker.conclusion.topic == target.conclusion.topic
                and attacker.conclusion.polarity == -target.conclusion.polarity
                and target.conclusion.polarity != 0)

    def _is_undercut(self, attacker: Claim, target: Claim) -> bool:
        """undercut：证据冲突——引用"同一条具体证据"且结论方向相反。

        真实论断前提带 evidence_key：仅当双方共享同一 evidence_key 才冲突；
        共享抽象渠道（source_id）但依据不同科目不构成冲突。
        无 evidence_key 的占位论断（mock）回退到共享 source_id 的原口径。
        """
        a_keys = {p.evidence_key for p in attacker.premises if p.evidence_key}
        t_keys = {p.evidence_key for p in target.premises if p.evidence_key}
        if a_keys or t_keys:
            shared = a_keys & t_keys
        else:
            shared = set(attacker.source_ids) & set(target.source_ids)
        return bool(shared) and attacker.conclusion.polarity == -target.conclusion.polarity

    def _is_undermine(self, attacker: Claim, target: Claim) -> bool:
        """undermine：推理跳跃（mock 规则：目标前提数不足 2，且攻击者自身可信）。"""
        return len(target.premises) < 2 and attacker.phi0 >= self.cfg.THETA

    def classify_attack(self, attacker: Claim,
                        target: Claim) -> AttackType | None:
        """公开接口：按 rebut > undercut > undermine 优先级返回攻击类型，否则 None。"""
        if attacker.claim_id == target.claim_id:
            return None
        if self._is_rebut(attacker, target):
            return AttackType.REBUT
        if self._is_undercut(attacker, target):
            return AttackType.UNDERCUT
        if self._is_undermine(attacker, target):
            return AttackType.UNDERMINE
        return None

    def build(self, claims: list[Claim]) -> list[AttackEdge]:
        edges: list[AttackEdge] = []
        for attacker in claims:
            for target in claims:
                at = self.classify_attack(attacker, target)
                if at is None:
                    continue
                edges.append(AttackEdge(attacker.claim_id, target.claim_id,
                                        at, attack_strength(attacker, at, self.cfg)))
        return edges

    @staticmethod
    def build_supports(claims: list[Claim]) -> list[SupportEdge]:
        """R_sup：同议题同极性的论断互相支持（供模块五拓扑序使用）。"""
        edges: list[SupportEdge] = []
        for i, a in enumerate(claims):
            for b in claims[i + 1:]:
                if (a.conclusion.topic == b.conclusion.topic
                        and a.conclusion.polarity == b.conclusion.polarity
                        and a.conclusion.polarity != 0):
                    edges.append(SupportEdge(a.claim_id, b.claim_id))
        return edges


def build_graph(claims: list[Claim], cfg: Config) -> ArgumentGraph:
    """f3 第一步：组装论辩图 G。"""
    builder = AttackBuilder(cfg)
    return ArgumentGraph(
        claims=claims,
        attacks=builder.build(claims),
        supports=builder.build_supports(claims),
    )


# ---------------------------------------------------------------- 定义8：迭代

def iterate_credibility(graph: ArgumentGraph,
                        cfg: Config) -> tuple[dict[int, float], int]:
    """按定义8 同步迭代至收敛，返回 (极限可信度映射, 实际迭代轮数)。

    每轮基于上一轮全部 phi 计算；达到 MAX_ITER 未收敛时取当前值并标记。
    """
    phi_prev = {a.claim_id: a.phi for a in graph.claims}
    for step in range(1, cfg.MAX_ITER + 1):
        phi_next: dict[int, float] = {}
        for a in graph.claims:
            incoming = graph.attacks_into(a.claim_id)
            attack_pressure = sum(
                saturation(phi_prev[e.attacker_id], cfg) * e.strength
                for e in incoming
            )
            phi_next[a.claim_id] = a.phi0 * (1.0 - min(1.0, attack_pressure))

        delta = max(abs(phi_next[cid] - phi_prev[cid]) for cid in phi_prev)
        phi_prev = phi_next
        if delta < cfg.EPSILON:
            break

    # 回写极限可信度 phi^inf 到各论断。
    for a in graph.claims:
        a.phi = phi_prev[a.claim_id]
    return phi_prev, step


# ---------------------------------------------------------------- 定义9：达标分类

def classify_claims(graph: ArgumentGraph,
                    cfg: Config) -> tuple[list[Claim], list[Claim]]:
    """返回 (A_pass, A_fix)；A_pass 即高信度集 A_high。"""
    passed = [a for a in graph.claims if a.phi >= cfg.THETA]
    fixed = [a for a in graph.claims if a.phi < cfg.THETA]
    return passed, fixed
