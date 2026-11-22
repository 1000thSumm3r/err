"""研究方法 vs baselines 的统一对比实验。

对每家目标公司分别运行：
    FULL  完整五模块方法（f1-f5）
    B1    单智能体一次性生成
    B2    多智能体无修正消融
统一用 core.metrics.evaluate 计算 Fact/Cons/Cov/目标值/可追溯率，
输出逐公司对比记录与跨公司均值，供论文实验章节直接引用。
"""

from __future__ import annotations

from dataclasses import asdict

from config import Config, DEFAULT_CONFIG
from core.metrics import evaluate
from baselines.baseline_single_agent import run_baseline1
from baselines.baseline_no_revision import run_baseline2
from experiments.mock_data import COMPANIES
from experiments.run_experiment import run_full_pipeline


def _row(label: str, claims, cfg: Config) -> dict[str, float | str]:
    s = evaluate(claims, cfg)
    return {"method": label,
            "Fact": round(s.fact, 4),
            "Cons": round(s.consistency, 4),
            "Cov": round(s.coverage, 4),
            "objective": round(s.objective, 4),
            "traceability": round(s.traceability, 4)}


def run_comparison(companies=None,
                   cfg: Config = DEFAULT_CONFIG) -> list[dict]:
    """返回逐公司、逐方法的对比行（mock 确定性结果）。"""
    companies = companies or COMPANIES
    rows: list[dict] = []
    for company in companies:
        full = run_full_pipeline(company, cfg)
        rows.append({"company": company.code,
                     **_row("FULL", full.final_claims, cfg),
                     "iter_rounds": full.iteration_rounds,
                     "revisions": full.revisions_used})
        rows.append({"company": company.code,
                     **_row("B1_one_shot", run_baseline1(company, cfg), cfg)})
        rows.append({"company": company.code,
                     **_row("B2_no_revision", run_baseline2(company, cfg), cfg)})
    return rows


def summarize(rows: list[dict]) -> dict[str, dict[str, float]]:
    """按方法汇总跨公司均值，并计算 FULL 相对 B1/B2 的目标值提升。"""
    agg: dict[str, list[dict]] = {}
    for r in rows:
        agg.setdefault(r["method"], []).append(r)
    means = {
        m: {k: round(sum(x[k] for x in rs) / len(rs), 4)
            for k in ("Fact", "Cons", "Cov", "objective", "traceability")}
        for m, rs in agg.items()
    }
    base = means["FULL"]["objective"]
    for m in ("B1_one_shot", "B2_no_revision"):
        means[m]["objective_gain_vs_FULL"] = round(
            base - means[m]["objective"], 4)
    return means


if __name__ == "__main__":
    result_rows = run_comparison()
    for row in result_rows:
        print(asdict(row) if not isinstance(row, dict) else row)
    print(summarize(result_rows))
