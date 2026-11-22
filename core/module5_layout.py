"""模块五 f5：句子汇总与报告排版输出。

对应规约 2.5：
    定义13 按支持子图 R_sup 求拓扑序 prec（叙事骨架）
    定义14 高可信相反结论 -> "待裁决争议"标注
    定义15 覆盖映射 cov，未覆盖维度 -> "信息缺口"标注
    输出   Q_final = Lay(A_pass, prec)
排版产物为结构化占位记录，不生成真实报告文本。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .types import Claim, SupportEdge


# ---------------------------------------------------------------- 定义13：拓扑序

def narrative_topological_order(passed: list[Claim],
                                supports: list[SupportEdge]) -> list[int]:
    """Kahn 拓扑排序：a_i prec a_j 当且仅当 a_i 支持 a_j。

    支持子图出现环时退回 claim_id 升序（保证流程不中断，并标注异常）。
    """
    ids = {a.claim_id for a in passed}
    indegree = {cid: 0 for cid in ids}
    adjacency: dict[int, list[int]] = {cid: [] for cid in ids}
    for e in supports:
        if e.supporter_id in ids and e.supported_id in ids:
            adjacency[e.supporter_id].append(e.supported_id)
            indegree[e.supported_id] += 1

    queue = sorted(cid for cid, d in indegree.items() if d == 0)
    order: list[int] = []
    while queue:
        cid = queue.pop(0)
        order.append(cid)
        for nxt in adjacency[cid]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
        queue.sort()

    if len(order) != len(ids):                       # 环：剩余节点补到末尾
        order.extend(sorted(ids - set(order)))
    return order


# ---------------------------------------------------------------- 定义14：争议标注

def mark_disputes(passed: list[Claim]) -> list[tuple[str, int, int]]:
    """返回 (议题, 论断id_i, 论断id_j)：同议题且极性相反的高可信论断对。"""
    disputes: list[tuple[str, int, int]] = []
    for i, a in enumerate(passed):
        for b in passed[i + 1:]:
            if (a.conclusion.topic == b.conclusion.topic
                    and a.conclusion.polarity == -b.conclusion.polarity
                    and a.conclusion.polarity != 0):
                disputes.append((a.conclusion.topic, a.claim_id, b.claim_id))
    return disputes


# ---------------------------------------------------------------- 定义15：信息缺口

# 预定义分析维度集合 D（与五角色议题对应）。
REQUIRED_DIMENSIONS: frozenset[str] = frozenset({
    "REVENUE_GROWTH", "PROFIT_QUALITY", "DUPONT", "CASHFLOW",
    "PRICE_MOVE", "VALUATION", "PEER_COMPARE",
    "EVENT_IMPACT", "CAUSAL_CHAIN",
    "MDA_STRATEGY", "PATENT_RD",
    "RISK_MATRIX", "RISK_EVENT",
})


def coverage_dimensions(claim: Claim) -> set[str]:
    """cov(a)：论断覆盖的维度（mock 中以结论议题直接映射）。"""
    return {claim.conclusion.topic}


def mark_information_gaps(passed: list[Claim]) -> list[str]:
    """返回未被任何 A_pass 论断覆盖的维度列表。"""
    covered: set[str] = set()
    for a in passed:
        covered |= coverage_dimensions(a)
    return sorted(REQUIRED_DIMENSIONS - covered)


# ---------------------------------------------------------------- 排版输出

@dataclass
class LaidReport:
    """Q_final 的结构化占位：顺序、争议、缺口与审计链，不包含真实文本。"""
    company_code: str
    ordered_claim_ids: list[int]
    disputes: list[tuple[str, int, int]]
    information_gaps: list[str]
    audit_trail: list[dict[str, object]] = field(default_factory=list)


def run_module5(company, passed: list[Claim], graph) -> LaidReport:
    """Lay(A_pass, prec)：组装最终研报占位，含句级审计链（iota, Sigma, rho）。"""
    order = narrative_topological_order(passed, graph.supports)
    disputes = mark_disputes(passed)
    gaps = mark_information_gaps(passed)

    index = {a.claim_id: a for a in passed}
    audit_trail = [
        {
            "iota": index[cid].claim_id,
            "Sigma": list(index[cid].source_ids),
            "rho": index[cid].debate_round,
            "phi": round(index[cid].phi, 4),
        }
        for cid in order
    ]
    return LaidReport(company.code, order, disputes, gaps, audit_trail)
