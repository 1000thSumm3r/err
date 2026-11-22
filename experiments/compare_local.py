"""真实本地数据上的 FULL / B1 / B2 对比实验。

与 compare.py 的区别：全部后端读取本地真实 CSV/TXT（RuleBased*），
不使用 mock、不联网、不调用 LLM，结果对同一数据确定性可复现。

    FULL  完整五模块（run_local_pipeline）
    B1    单智能体一次性生成（真实论断但剥离句级审计链，矛盾保留）
    B2    多智能体无修正消融（真实后端跑 f1-f3，跳过 f4，未达标直接丢弃）
结果同时打印并落盘到 outputs/，供论文实验章节直接引用。
"""

from __future__ import annotations

import csv
from pathlib import Path

from config import Config, DEFAULT_CONFIG
from core.local_data import LocalDataProvider
from core.metrics import evaluate
from core.module1_agents import build_team
from core.module2_generation import run_module2
from core.module3_argumentation import (build_graph, classify_claims,
                                        iterate_credibility)
from core.types import Claim
from experiments.mock_data import COMPANIES
from experiments.rule_backend import RuleBasedGenerationBackend
from experiments.run_local import run_local_pipeline

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "outputs"
COLUMNS = ["company", "method", "Fact", "Cons", "Cov", "objective",
           "traceability", "iter_rounds", "revisions"]


def _row(label: str, claims, cfg: Config,
         iter_rounds: str = "", revisions: str = "") -> dict:
    s = evaluate(claims, cfg)
    return {"company": "", "method": label,
            "Fact": round(s.fact, 4), "Cons": round(s.consistency, 4),
            "Cov": round(s.coverage, 4), "objective": round(s.objective, 4),
            "traceability": round(s.traceability, 4),
            "iter_rounds": iter_rounds, "revisions": revisions}


def local_baseline1(company, dp: LocalDataProvider, cfg: Config) -> list[Claim]:
    """B1：真实数据一次性生成，剥离前提/数据源（无审计链），矛盾保留。"""
    raw = RuleBasedGenerationBackend(dp).generate_claims(team=None, company=company)
    return [Claim(
        claim_id=a.claim_id, agent_id="single_agent", premises=[],
        conclusion=a.conclusion, claim_type=a.claim_type,
        source_ids=[], methods=[], debate_round=0, phi0=0.0, phi=0.0)
        for a in raw]


def local_baseline2(company, dp: LocalDataProvider, cfg: Config) -> list[Claim]:
    """B2：真实后端跑 f1-f3，跳过 f4，未达标论断直接丢弃。"""
    team = build_team(agents_per_role=1)
    claims = run_module2(team, company, RuleBasedGenerationBackend(dp), cfg)
    graph = build_graph(claims, cfg)
    iterate_credibility(graph, cfg)
    passed, _fixed = classify_claims(graph, cfg)
    return passed


def run_local_comparison(cfg: Config = DEFAULT_CONFIG,
                         data_root=None) -> list[dict]:
    dp = LocalDataProvider(data_root)
    rows: list[dict] = []
    for company in COMPANIES:
        full = run_local_pipeline(company, cfg, dp)
        r = _row("FULL", full.final_claims, cfg,
                 full.iteration_rounds, full.revisions_used)
        r["company"] = company.code
        rows.append(r)

        for label, claims in (
                ("B1_one_shot", local_baseline1(company, dp, cfg)),
                ("B2_no_revision", local_baseline2(company, dp, cfg))):
            r = _row(label, claims, cfg)
            r["company"] = company.code
            rows.append(r)
    return rows


def summarize(rows: list[dict]) -> dict[str, dict[str, float]]:
    """按方法汇总跨公司均值，并计算 FULL 相对 B1/B2 的目标值差。"""
    agg: dict[str, list[dict]] = {}
    for r in rows:
        agg.setdefault(r["method"], []).append(r)
    keys = ("Fact", "Cons", "Cov", "objective", "traceability")
    means = {m: {k: round(sum(x[k] for x in rs) / len(rs), 4) for k in keys}
             for m, rs in agg.items()}
    base = means["FULL"]["objective"]
    for m in ("B1_one_shot", "B2_no_revision"):
        means[m]["objective_gain_vs_FULL"] = round(base - means[m]["objective"], 4)
    return means


def _write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    detail = run_local_comparison()
    summary = summarize(detail)

    for r in detail:
        print(r)
    print("\n跨公司均值：")
    for method, vals in summary.items():
        print(method, vals)

    _write_csv(OUTPUT_DIR / "local_comparison_detail.csv", detail, COLUMNS)
    summary_rows = [{"method": m, **vals} for m, vals in summary.items()]
    _write_csv(OUTPUT_DIR / "local_comparison_summary.csv", summary_rows,
               ["method", "Fact", "Cons", "Cov", "objective",
                "traceability", "objective_gain_vs_FULL"])
    print(f"\n已落盘：{OUTPUT_DIR}")
