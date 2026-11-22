"""LLM 版 instrumented pipeline：五模块真实计算 + LLM 生成/修正，逐步留快照。

与 visualization/snapshot.py 的区别仅在生成/修正后端：
    * 生成、修正候选由 LLM 后端（experiments/llm_backend.py）完成；
    * 攻击/迭代/三硬约束/Ψ/argmax/拓扑等数学逻辑完全复用，不重写；
    * 快照额外记录每条论断与每次修正的 backend（llm / rule_fallback），
      以及 LLM 后端的审计信息，便于复盘与方法优化。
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
                                   select_best_candidate, similarity,
                                   _estimate_psi)
from core.module5_layout import run_module5
from core.svg_chart import line_chart
from core.types import Claim
from experiments.llm_backend import LLMGenerationBackend, LLMRevisionBackend
from visualization.render_text import render_sentence


def _attack_reason(edge, graph) -> str:
    target = graph.claim_by_id(edge.target_id)
    if edge.attack_type.value == "rebut":
        return "同议题结论相反，直接反驳结论"
    if edge.attack_type.value == "undercut":
        return "引用同一条具体证据且结论相反，攻击前提"
    return (f"目标仅含{len(target.premises)}个前提，推理链薄弱，"
            "攻击者可信度达标，削弱推理")


def _illegal_reason(candidate, claim, high, graph, cfg):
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


def _phi_map(claims):
    return {str(a.claim_id): round(a.phi, 4) for a in claims}


def _pass_rate(passed, total):
    """句级可采用率：高可信（phi>=theta）论断占全部论断的比例。"""
    return round(len(passed) / total, 4) if total else 0.0


def _role_backend_map(gen_audit: dict, company_code: str) -> dict[str, str]:
    """归一化生成审计为 {role: backend}。"""
    entry = gen_audit.get(company_code, {})
    per_role = entry.get("per_role", {})
    out = {}
    for role, info in per_role.items():
        out[role] = info if isinstance(info, str) else info.get("backend", "llm")
    return out


def build_llm_snapshot(company, cfg: Config, provider: LocalDataProvider,
                       gen_backend: LLMGenerationBackend,
                       rev_backend: LLMRevisionBackend) -> dict:
    # ---- f1 ----
    team = build_team(agents_per_role=1)
    team_snap = [{
        "agent_id": ag.agent_id, "role": ag.role.value,
        "permission": sorted(ag.permission),
        "topics": sorted(ag.template.allowed_topics),
        "methods": sorted(ag.template.methods)} for ag in team.agents]

    # ---- f2（LLM 生成 + run_module2 赋 phi0 + S/R/I）----
    # 复用 run_module2：边界/权限校验与 phi0 赋值与已验证路径完全一致，
    # LLMGenerationBackend 仅作为可替换的生成后端注入。
    claims = run_module2(team, company, gen_backend, cfg)
    role_backend = _role_backend_map(gen_backend.audit, company.code)
    claims_snap = []
    for a in claims:
        s, r, i = (trace_quality(a), reasoning_validity(a, cfg),
                   info_independence(a, claims, cfg))
        claims_snap.append({
            "id": a.claim_id, "agent": a.agent_id, "role": a.role.value,
            "type": a.claim_type.value, "topic": a.conclusion.topic,
            "polarity": a.conclusion.polarity,
            "backend": role_backend.get(a.role.value, "llm"),
            "premises": [{"pid": p.premise_id, "source": p.source_id,
                          "value": p.value, "evidence_key": p.evidence_key}
                         for p in a.premises],
            "sources": sorted(a.source_ids), "methods": list(a.methods),
            "S": round(s, 4), "R": round(r, 4), "I": round(i, 4),
            "phi0": round(a.phi0, 4), "sentence": render_sentence(a)})

    # ---- f3 攻击 ----
    graph = build_graph(claims, cfg)
    attacks_snap = [{
        "attacker": e.attacker_id, "target": e.target_id,
        "type": e.attack_type.value, "strength": round(e.strength, 4),
        "reason": _attack_reason(e, graph)} for e in graph.attacks]

    # ---- f3 逐轮迭代 ----
    rounds = [{"round": 0, "phi": _phi_map(graph.claims), "delta": None}]
    phi_prev = {a.claim_id: a.phi for a in graph.claims}
    step = 0
    for step in range(1, cfg.MAX_ITER + 1):
        phi_next = {}
        for a in graph.claims:
            pressure = sum(saturation(phi_prev[e.attacker_id], cfg) * e.strength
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

    passed, fixed = classify_claims(graph, cfg)
    class_snap = {"passed": [a.claim_id for a in passed],
                  "fixed": [a.claim_id for a in fixed]}

    # ---- f4 LLM 系统级定向修正（可采用率收敛判据，而非仅数值稳定）----
    high_claims, cur_graph, cur_fixed = passed, graph, fixed
    total_n = len(graph.claims)
    revision_rounds = []
    fix_attempts: dict[int, int] = {}   # 当前论断 id -> 已被定向修正次数
    system_converged = False
    stop_reason = None

    # 基线：未做任何系统修正时的可采用率。
    pass_rate_history = [{
        "rho": 0, "pass_rate": _pass_rate(high_claims, total_n),
        "n_passed": len(high_claims), "n_total": total_n}]

    for rho in range(1, cfg.REVISION_MAX_ROUNDS + 1):
        # 单论断修正上限 RHO_MAX：超过则该条不再尝试（exhausted），
        # 但系统循环继续处理其余可修论断，直到整体达标或系统轮次耗尽。
        repairable = [c for c in cur_fixed
                      if fix_attempts.get(c.claim_id, 0) < cfg.RHO_MAX]
        exhausted = [c for c in cur_fixed
                     if fix_attempts.get(c.claim_id, 0) >= cfg.RHO_MAX]
        if not repairable:
            revision_rounds.append({
                "rho": rho, "items": [], "action": "no_repairable",
                "exhausted": [c.claim_id for c in exhausted]})
            stop_reason = "no_repairable"
            break

        items, replacements = [], []
        for claim in repairable:
            defect = diagnose_defect(claim, cur_graph, cfg)
            raw_cands = rev_backend.propose_candidates(claim, defect, company)
            cand_snaps = []
            for x in raw_cands:
                legal = is_legal_candidate(x, claim, high_claims, cur_graph, cfg)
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
            best = select_best_candidate(claim, raw_cands, high_claims,
                                         cur_graph, cfg)
            items.append({"claim_id": claim.claim_id, "defect": defect.value,
                          "candidates": cand_snaps,
                          "selected_id": best.claim_id if best else None})
            if best:
                best.debate_round = rho
                replacements.append((claim.claim_id, best))

        if not replacements:
            revision_rounds.append({"rho": rho, "items": items,
                                    "action": "no_legal_candidate"})
            stop_reason = "no_legal_candidate"
            break

        for old_id, new_claim in replacements:
            # 新论断继承同一议题的修正计数并 +1，再执行图上替换。
            fix_attempts[new_claim.claim_id] = fix_attempts.get(old_id, 0) + 1
            cur_graph.replace_claim(old_id, new_claim)
        cur_graph = build_graph(cur_graph.claims, cfg)
        iterate_credibility(cur_graph, cfg)   # 替换后数值重新迭代至收敛
        high_claims, cur_fixed = classify_claims(cur_graph, cfg)
        cur_rate = _pass_rate(high_claims, total_n)
        pass_rate_history.append({
            "rho": rho, "pass_rate": cur_rate,
            "n_passed": len(high_claims), "n_total": total_n})
        revision_rounds.append({
            "rho": rho, "items": items, "action": "replaced",
            "pass_rate": cur_rate,
            "exhausted": [c.claim_id for c in exhausted],
            "after": {"passed": [a.claim_id for a in high_claims],
                      "fixed": [a.claim_id for a in cur_fixed],
                      "phi": _phi_map(cur_graph.claims)}})

        # 系统收敛判据：数值已收敛（每次替换后均迭代至 EPSILON）且
        # 句级可采用率达到目标；不达标则继续定向修正。
        if cur_rate >= cfg.PASS_RATE_TARGET:
            system_converged = True
            stop_reason = "pass_rate_target_met"
            break
    else:
        # 达到系统硬上限 REVISION_MAX_ROUNDS 仍未达标，诚实标记未完全收敛。
        stop_reason = "max_rounds_reached"

    final_pass_rate = _pass_rate(high_claims, total_n)

    # ---- f5 ----
    report = run_module5(company, high_claims, cur_graph)
    index = {a.claim_id: a for a in high_claims}
    final_sentences = [{
        "id": cid, "sentence": render_sentence(index[cid]),
        "phi": round(index[cid].phi, 4),
        "sources": sorted(index[cid].source_ids),
        "rho": index[cid].debate_round} for cid in report.ordered_claim_ids]

    # 收敛曲线（Python 侧用真实逐轮 phi 生成，HTML 只内联展示，不重算）。
    x_labels = [str(r["round"]) for r in rounds]
    curve_series = {
        f"#{a.claim_id} {a.role.value}":
        [r["phi"].get(str(a.claim_id)) for r in rounds]
        for a in claims}
    convergence_svg = line_chart(
        curve_series, x_labels,
        f"可信度收敛曲线 · {company.name}（{company.code}）", 0.0, 1.0)

    return {
        "company": {"code": company.code, "name": company.name,
                    "industry": company.industry},
        "llm_mode": gen_backend.client.mode,
        "generation_audit": gen_backend.audit.get(company.code, {}),
        "config": {"theta": cfg.THETA, "epsilon": cfg.EPSILON,
                   "W_S": cfg.W_S, "W_R": cfg.W_R, "W_I": cfg.W_I,
                   "lambda": cfg.LAMBDA, "tau_anchor": cfg.TAU_ANCHOR,
                   "rho_max": cfg.RHO_MAX,
                   "pass_rate_target": cfg.PASS_RATE_TARGET,
                   "revision_max_rounds": cfg.REVISION_MAX_ROUNDS},
        "sources": {sid: {"layer": ds.layer.value, "authority": ds.authority}
                    for sid, ds in SOURCE_REGISTRY.items()},
        "team": team_snap,
        "claims": claims_snap,
        "attacks": attacks_snap,
        "iteration": {"rounds": rounds, "converged_round": step},
        "convergence_svg": convergence_svg,
        "classification": class_snap,
        "revision": {"rounds": revision_rounds,
                     "pass_rate_history": pass_rate_history,
                     "system_converged": system_converged,
                     "stop_reason": stop_reason,
                     "final_pass_rate": final_pass_rate,
                     "audit": rev_backend.audit.get(company.code, [])},
        "final": {
            "order": report.ordered_claim_ids,
            "disputes": [{"topic": d[0], "i": d[1], "j": d[2]}
                         for d in report.disputes],
            "gaps": report.information_gaps,
            "audit": report.audit_trail,
            "sentences": final_sentences,
            "full_text": "".join(s["sentence"] for s in final_sentences)},
    }


def build_all_llm_snapshots(cfg: Config = None, data_root=None) -> dict:
    """对 5 家公司构建 LLM 快照。

    每家公司使用独立的生成/修正后端实例，使其 id 均从 1（修正候选从 5000）
    开始，保证跨公司论断 id 对齐、可复现、便于方法对比；LLM 缓存按 prompt
    哈希全局共享，故不影响 live 调用的缓存命中与成本。
    """
    from config import DEFAULT_CONFIG
    from experiments.mock_data import COMPANIES
    cfg = cfg or DEFAULT_CONFIG
    provider = LocalDataProvider(data_root)
    out = {}
    for company in COMPANIES:
        gen_backend = LLMGenerationBackend(provider)
        rev_backend = LLMRevisionBackend(provider)
        out[company.code] = build_llm_snapshot(
            company, cfg, provider, gen_backend, rev_backend)
    return out
