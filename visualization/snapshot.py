"""带快照的 instrumented pipeline：复用五模块真实计算，逐步捕获中间状态。

不重写任何数学公式，只在模块函数调用之间记录快照（S/R/I、攻击边、逐轮 phi、
诊断/候选/合法性/argmax、拓扑/争议/缺口、自然语言句子），输出可 JSON 序列化的
纯 dict，供 HTML 做分步可视化。
"""

from __future__ import annotations

from config import Config
from core.data_layer import SOURCE_REGISTRY
from core.local_data import LocalDataProvider
from core.module1_agents import build_team
from core.module2_generation import (info_independence, reasoning_validity,
                                     run_module2, trace_quality)
from core.module3_argumentation import (build_graph, classify_claims,
                                        iterate_credibility, saturation)
from core.module4_revision import (attacked_sources, coherence,
                                   diagnose_defect, is_legal_candidate,
                                   select_best_candidate,
                                   similarity, _estimate_psi)
from core.module5_layout import run_module5
from core.types import Claim
from experiments.rule_backend import (RuleBasedGenerationBackend,
                                      RuleBasedRevisionBackend)
from visualization.render_text import render_sentence


# ---------------------------------------------------------------- 辅助

def _attack_reason(edge, graph) -> str:
    target = graph.claim_by_id(edge.target_id)
    if edge.attack_type.value == "rebut":
        return "同议题结论相反，直接反驳结论"
    if edge.attack_type.value == "undercut":
        return "引用同一条具体证据且结论相反，攻击前提"
    return (f"目标仅含{len(target.premises)}个前提，推理链薄弱，"
            "攻击者可信度达标，削弱推理")


def _illegal_reason(candidate, claim, high, graph, cfg) -> str | None:
    if similarity(candidate.conclusion, claim.conclusion) < cfg.TAU_ANCHOR:
        return "违反 C1 议题锚定（议题漂移）"
    must_keep = set(claim.source_ids) - attacked_sources(claim, graph)
    if not must_keep.issubset(set(candidate.source_ids)):
        return "违反 C2 数据源保序（丢失未受攻击来源）"
    for h in high:
        if (h.conclusion.topic == candidate.conclusion.topic
                and h.conclusion.polarity == -candidate.conclusion.polarity):
            return "违反 C3 高信度相容（与高可信结论矛盾）"
    return None


def _phi_map(claims) -> dict[str, float]:
    return {str(a.claim_id): round(a.phi, 4) for a in claims}


# ---------------------------------------------------------------- 主流程

def build_snapshot(company, cfg: Config, provider: LocalDataProvider) -> dict:
    # ---- f1：团队与权限 ----
    team = build_team(agents_per_role=1)
    team_snap = [{
        "agent_id": ag.agent_id, "role": ag.role.value,
        "permission": sorted(ag.permission),
        "topics": sorted(ag.template.allowed_topics),
        "methods": sorted(ag.template.methods),
    } for ag in team.agents]

    # ---- f2：句级生成 + S/R/I 分解 ----
    claims = run_module2(
        team, company, RuleBasedGenerationBackend(provider), cfg)
    claims_snap = []
    for a in claims:
        s, r, i = (trace_quality(a), reasoning_validity(a, cfg),
                   info_independence(a, claims, cfg))
        claims_snap.append({
            "id": a.claim_id, "agent": a.agent_id, "role": a.role.value,
            "type": a.claim_type.value, "topic": a.conclusion.topic,
            "polarity": a.conclusion.polarity,
            "premises": [{"pid": p.premise_id, "source": p.source_id,
                          "value": p.value, "evidence_key": p.evidence_key}
                         for p in a.premises],
            "sources": sorted(a.source_ids), "methods": list(a.methods),
            "S": round(s, 4), "R": round(r, 4), "I": round(i, 4),
            "phi0": round(a.phi0, 4), "sentence": render_sentence(a),
        })

    # ---- f3：论辩图与攻击边 ----
    graph = build_graph(claims, cfg)
    attacks_snap = [{
        "attacker": e.attacker_id, "target": e.target_id,
        "type": e.attack_type.value, "strength": round(e.strength, 4),
        "reason": _attack_reason(e, graph),
    } for e in graph.attacks]

    # ---- f3：可信度逐轮迭代（记录每轮）----
    rounds = [{"round": 0, "phi": _phi_map(graph.claims), "delta": None}]
    phi_prev = {a.claim_id: a.phi for a in graph.claims}
    for step in range(1, cfg.MAX_ITER + 1):
        phi_next = {}
        for a in graph.claims:
            pressure = sum(
                saturation(phi_prev[e.attacker_id], cfg) * e.strength
                for e in graph.attacks_into(a.claim_id))
            phi_next[a.claim_id] = a.phi0 * (1.0 - min(1.0, pressure))
        delta = max(abs(phi_next[k] - phi_prev[k]) for k in phi_prev)
        phi_prev = phi_next
        rounds.append({"round": step,
                       "phi": {str(k): round(v, 4) for k, v in phi_next.items()},
                       "delta": round(delta, 6)})
        if delta < cfg.EPSILON:
            break
    for a in graph.claims:
        a.phi = phi_prev[a.claim_id]

    # ---- f3：达标分类 ----
    passed, fixed = classify_claims(graph, cfg)
    class_snap = {"passed": [a.claim_id for a in passed],
                  "fixed": [a.claim_id for a in fixed]}

    # ---- f4：定向修正逐轮（诊断/候选/合法性/argmax）----
    rev_backend = RuleBasedRevisionBackend(provider)
    high_claims, cur_graph, cur_fixed = passed, graph, fixed
    revision_rounds = []
    for rho in range(1, cfg.RHO_MAX + 1):
        if not cur_fixed:
            break
        items, replacements = [], []
        for claim in cur_fixed:
            defect = diagnose_defect(claim, cur_graph, cfg)
            raw_cands = rev_backend.propose_candidates(claim, defect)
            cand_snaps = []
            for x in raw_cands:
                legal = is_legal_candidate(
                    x, claim, high_claims, cur_graph, cfg)
                reason = None if legal else _illegal_reason(
                    x, claim, high_claims, cur_graph, cfg)
                psi = _estimate_psi(x, cur_graph, cfg) if legal else None
                objective = ((psi - claim.phi)
                            + cfg.LAMBDA * coherence(x, high_claims)
                            if legal else None)
                cand_snaps.append({
                    "id": x.claim_id, "legal": legal,
                    "reject_reason": reason,
                    "psi": round(psi, 4) if psi is not None else None,
                    "objective": round(objective, 4)
                    if objective is not None else None,
                    "n_premises": len(x.premises),
                    "sources": sorted(x.source_ids)})
            best = select_best_candidate(
                claim, raw_cands, high_claims, cur_graph, cfg)
            items.append({"claim_id": claim.claim_id,
                          "defect": defect.value,
                          "candidates": cand_snaps,
                          "selected_id": best.claim_id if best else None})
            if best:
                best.debate_round = rho
                replacements.append((claim.claim_id, best))

        if not replacements:
            revision_rounds.append({"rho": rho, "items": items,
                                   "action": "no_legal_candidate"})
            break
        for old_id, new_claim in replacements:
            cur_graph.replace_claim(old_id, new_claim)
        cur_graph = build_graph(cur_graph.claims, cfg)
        iterate_credibility(cur_graph, cfg)
        high_claims, cur_fixed = classify_claims(cur_graph, cfg)
        revision_rounds.append({
            "rho": rho, "items": items, "action": "replaced",
            "after": {"passed": [a.claim_id for a in high_claims],
                      "fixed": [a.claim_id for a in cur_fixed],
                      "phi": _phi_map(cur_graph.claims)}})

    # ---- f5：成文 ----
    report = run_module5(company, high_claims, cur_graph)
    index = {a.claim_id: a for a in high_claims}
    final_sentences = [{
        "id": cid, "sentence": render_sentence(index[cid]),
        "phi": round(index[cid].phi, 4),
        "sources": sorted(index[cid].source_ids),
        "rho": index[cid].debate_round,
    } for cid in report.ordered_claim_ids]

    return {
        "company": {"code": company.code, "name": company.name,
                    "industry": company.industry},
        "config": {"theta": cfg.THETA, "epsilon": cfg.EPSILON,
                   "W_S": cfg.W_S, "W_R": cfg.W_R, "W_I": cfg.W_I,
                   "lambda": cfg.LAMBDA, "tau_anchor": cfg.TAU_ANCHOR,
                   "rho_max": cfg.RHO_MAX},
        "sources": {sid: {"layer": ds.layer.value,
                          "authority": ds.authority}
                    for sid, ds in SOURCE_REGISTRY.items()},
        "team": team_snap,
        "claims": claims_snap,
        "attacks": attacks_snap,
        "iteration": {"rounds": rounds, "converged_round": step},
        "classification": class_snap,
        "revision": {"rounds": revision_rounds},
        "final": {
            "order": report.ordered_claim_ids,
            "disputes": [{"topic": d[0], "i": d[1], "j": d[2]}
                         for d in report.disputes],
            "gaps": report.information_gaps,
            "audit": report.audit_trail,
            "sentences": final_sentences,
            "full_text": "".join(s["sentence"] for s in final_sentences)},
    }


def build_all_snapshots(cfg: Config = None,
                        data_root=None) -> dict:
    """对 5 家公司分别构建快照，按公司代码组织。"""
    from config import DEFAULT_CONFIG
    from experiments.mock_data import COMPANIES
    cfg = cfg or DEFAULT_CONFIG
    provider = LocalDataProvider(data_root)
    return {c.code: build_snapshot(c, cfg, provider) for c in COMPANIES}
