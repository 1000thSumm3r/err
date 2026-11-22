"""真实本地数据冒烟测试：验证适配层与五模块在真实数据上跑通。

运行：python -m tests.test_local（在项目根目录）
聚焦真实数据特性：公司发现、科目回退、真实数值、来源合法、可追溯、收敛。
"""

from __future__ import annotations

from core.data_layer import PERMISSIONS
from core.local_data import LocalDataProvider
from core.types import Role
from experiments.mock_data import COMPANIES
from experiments.run_local import run_all_companies, run_local_pipeline


def test_provider_discovers_companies() -> None:
    dp = LocalDataProvider()
    assert len(dp.company_dirs) == 5
    assert {c.code for c in COMPANIES} == set(dp.company_dirs)


def test_financial_values_real_and_fallback() -> None:
    dp = LocalDataProvider()
    # 通用公司：营业总收入可读且为正。
    mao = next(c for c in COMPANIES if c.code == "600519")
    _k, rev = dp.revenue(mao, 2025)
    assert rev is not None and rev > 0
    # 招商银行：无营业总收入，靠回退到"营业收入"仍可读。
    cmb = next(c for c in COMPANIES if c.code == "600036")
    k, rev_cmb = dp.revenue(cmb, 2025)
    assert k == "营业收入" and rev_cmb is not None and rev_cmb > 0
    _kp, np_cmb = dp.net_profit(cmb, 2025)
    assert np_cmb is not None


def test_local_pipeline_runs_all_companies() -> None:
    results = run_all_companies()
    assert len(results) == 5
    for r in results:
        assert r.final_passed_count >= 1
        assert r.iteration_rounds >= 1
        assert r.iteration_rounds <= 100
        for val in (r.scores.fact, r.scores.consistency,
                    r.scores.coverage, r.scores.objective,
                    r.scores.traceability):
            assert 0.0 <= val <= 1.0


def test_claims_are_traceable_with_real_values() -> None:
    dp = LocalDataProvider()
    mao = next(c for c in COMPANIES if c.code == "600519")
    r = run_local_pipeline(mao, provider=dp)
    for claim in r.final_claims:
        # 前提携带真实数值，来源在角色权限内，审计链完整。
        assert claim.premises
        assert claim.source_ids
        assert set(claim.source_ids).issubset(PERMISSIONS[claim.role])
        assert all(p.value is not None for p in claim.premises)
    assert r.scores.traceability == 1.0
    assert r.report.audit_trail


def test_no_phantom_missing_sources() -> None:
    """真实论断不得引用本地缺失源（tushare/cnipa/qcc/supply_chain）。"""
    missing = {"tushare", "cnipa", "qcc", "supply_chain"}
    for r in run_all_companies():
        for claim in r.final_claims:
            assert not set(claim.source_ids) & missing


def run_all() -> None:
    test_provider_discovers_companies()
    test_financial_values_real_and_fallback()
    test_local_pipeline_runs_all_companies()
    test_claims_are_traceable_with_real_values()
    test_no_phantom_missing_sources()
    print("local-data tests passed")


if __name__ == "__main__":
    run_all()
