"""模块四 f4：约束条件下的不漂移定向修正。

对应规约 2.4：
    定义10 d(a) in {src, infer, unver, rebut_missed}  缺陷诊断
    定义11 a' = argmax_{x in C(a)} [Delta Psi(x,a) + lambda Coh(x, A_high)]
           C1 议题锚定 / C2 数据源保序 / C3 高信度相容
    定义12 修正-复测闭环，至 phi(a') >= theta 或 rho_max
修正候选由后端生成（mock 为确定性占位），三硬约束过滤与目标函数选择真实实现。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from config import Config
from .data_layer import SOURCE_REGISTRY
from .module2_generation import initial_credibility
from .module3_argumentation import (AttackBuilder, build_graph,
                                   classify_claims, iterate_credibility,
                                   saturation)
from .types import AttackType, Claim, DefectType


# ---------------------------------------------------------------- 修正后端接口

class RevisionBackend(Protocol):
    """LLM 修正接口：按缺陷类型产出修正候选（mock 为确定性占位）。"""

    def propose_candidates(self, claim: Claim,
                           defect: DefectType) -> list[Claim]:
        ...


# ---------------------------------------------------------------- 定义10：诊断

def diagnose_defect(claim: Claim, graph, cfg: Config) -> DefectType:
    """按规则定位可信度低下的单一主因（优先级：rebut_missed > src > infer > unver）。"""
    # 未考虑反方观点：存在来自高可信攻击者的攻击边。
    for edge in graph.attacks_into(claim.claim_id):
        attacker = graph.claim_by_id(edge.attacker_id)
        if attacker.phi >= cfg.THETA:
            return DefectType.REBUT_MISSED

    # 前提质量差：前提依据数据源的平均权威性过低。
    if claim.premises:
        avg_au = sum(SOURCE_REGISTRY[p.source_id].authority
                     for p in claim.premises) / len(claim.premises)
        if avg_au < 0.7:
            return DefectType.SRC

    # 推理跳跃：前提数不足完整推理所需的一半。
    if len(claim.premises) < max(1, cfg.K_MAX // 2):
        return DefectType.INFER

    # 其余归为缺乏独立验证。
    return DefectType.UNVER


# ---------------------------------------------------------------- 定义11：三硬约束

def similarity(conclusion_x, conclusion_a) -> float:
    """sim 占位：同议题取 1.0，不同议题取 0.0（正式版替换为嵌入余弦相似度）。"""
    return 1.0 if conclusion_x.topic == conclusion_a.topic else 0.0


def attacked_sources(claim: Claim, graph) -> set[str]:
    """Sigma_att(a)：受 undercut 攻击的数据源集。"""
    out: set[str] = set()
    for edge in graph.attacks_into(claim.claim_id):
        if edge.attack_type.value == "undercut":
            out.update(claim.source_ids)
    return out


def is_legal_candidate(candidate: Claim, claim: Claim,
                       high_claims: list[Claim], graph,
                       cfg: Config) -> bool:
    """C(a) 过滤：三条硬约束全部成立才合法。"""
    # C1 议题锚定：sim(gamma(x), gamma(a)) >= tau_anchor。
    if similarity(candidate.conclusion, claim.conclusion) < cfg.TAU_ANCHOR:
        return False

    # C2 数据源保序：Sigma(a) \ Sigma_att(a) subset Sigma(x)。
    must_keep = set(claim.source_ids) - attacked_sources(claim, graph)
    if not must_keep.issubset(set(candidate.source_ids)):
        return False

    # C3 高信度相容：与 A_high 中任一结论不得同议题反极性。
    for h in high_claims:
        if (h.conclusion.topic == candidate.conclusion.topic
                and h.conclusion.polarity == -candidate.conclusion.polarity):
            return False
    return True


# ---------------------------------------------------------------- 定义11：目标函数

def _estimate_psi(candidate: Claim, graph, cfg: Config) -> float:
    """Psi(x) = phi^inf(x) 的单候选估算：重算 phi0 后施加当前攻击压力。"""
    all_claims = graph.claims + [candidate]
    phi0 = initial_credibility(candidate, all_claims, cfg)
    candidate.phi0 = phi0

    builder = AttackBuilder(cfg)
    base_coef = {
        AttackType.REBUT: cfg.AS_REBUT,
        AttackType.UNDERCUT: cfg.AS_UNDERCUT,
        AttackType.UNDERMINE: cfg.AS_UNDERMINE,
    }
    pressure = 0.0
    for other in graph.claims:
        at = builder.classify_attack(other, candidate)
        if at is None:
            continue
        pressure += saturation(other.phi, cfg) * base_coef[at]
    return phi0 * (1.0 - min(1.0, pressure))


def coherence(candidate: Claim, high_claims: list[Claim]) -> float:
    """Coh(x, A_high) = (1/|A_high|) sum_j sim(gamma(x), gamma(a_j))。"""
    if not high_claims:
        return 0.0
    return sum(similarity(candidate.conclusion, h.conclusion)
               for h in high_claims) / len(high_claims)


def select_best_candidate(claim: Claim, candidates: list[Claim],
                          high_claims: list[Claim], graph,
                          cfg: Config) -> Claim | None:
    """定义11 argmax：在合法候选中选目标值最大者；无合法候选返回 None。"""
    best, best_score = None, float("-inf")
    for x in candidates:
        if not is_legal_candidate(x, claim, high_claims, graph, cfg):
            continue
        psi_x = _estimate_psi(x, graph, cfg)
        objective = (psi_x - claim.phi) + cfg.LAMBDA * coherence(x, high_claims)
        if objective > best_score:
            best, best_score = x, objective
    return best


# ---------------------------------------------------------------- 定义12：闭环

@dataclass
class RevisionResult:
    graph: ArgumentGraph
    passed: list[Claim]
    fixed: list[Claim]
    revisions_used: int


def run_module4(graph, fixed: list[Claim], high_claims: list[Claim],
                backend: RevisionBackend, cfg: Config) -> RevisionResult:
    """修正-复测闭环：每轮诊断->候选->选择->替换，重建图并复测，至收敛或 rho_max。"""
    revisions_used = 0
    for rho in range(1, cfg.RHO_MAX + 1):
        if not fixed:
            break

        # 整轮基于轮初 graph 快照完成诊断与候选选择，避免边在中途悬空。
        replacements: list[tuple[int, Claim]] = []
        for claim in fixed:
            defect = diagnose_defect(claim, graph, cfg)
            candidates = backend.propose_candidates(claim, defect)
            best = select_best_candidate(
                claim, candidates, high_claims, graph, cfg)
            if best is not None:
                best.debate_round = rho      # 记录修正轮次
                replacements.append((claim.claim_id, best))

        if not replacements:
            break                            # 无合法候选，继续迭代无意义

        # 统一应用替换后，定义12：重建 G'（重连攻击/支持边）并整体复测。
        for old_id, new_claim in replacements:
            graph.replace_claim(old_id, new_claim)
        revisions_used += len(replacements)

        graph = build_graph(graph.claims, cfg)
        iterate_credibility(graph, cfg)
        high_claims, fixed = classify_claims(graph, cfg)

    return RevisionResult(graph, high_claims, fixed, revisions_used)
