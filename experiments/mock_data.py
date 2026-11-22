"""伪代码阶段的确定性 mock 数据与后端实现。

内容：
    5 家代表性目标公司（与任务书 4.1 一致）
    MockGenerationBackend  生成结构化占位论断，内含矛盾/弱前提/单来源等情形，
                           使论辩、迭代、修正全流程有可处理的对象
    MockRevisionBackend    按定义10 缺陷类型生成修正候选
所有结论均为 (议题, 极性) 占位，不含真实文本，不发起网络请求。
"""

from __future__ import annotations

from core.types import (Claim, ClaimType, Company, Conclusion, Premise,
                        Role)


# ---------------------------------------------------------------- 目标公司

COMPANIES: list[Company] = [
    Company("600519", "贵州茅台", "食品饮料"),
    Company("300750", "宁德时代", "电力设备"),
    Company("600036", "招商银行", "银行"),
    Company("600309", "万华化学", "化工"),
    Company("688981", "中芯国际", "电子"),
]


# ---------------------------------------------------------------- 工具函数

def _make_premises(claim_id: int, source_ids: list[str],
                   count: int) -> list[Premise]:
    """生成 count 个前提，循环分配到给定数据源；value 为占位序号。"""
    return [
        Premise(f"p{claim_id}_{k}", source_ids[k % len(source_ids)],
                value=float(k))
        for k in range(count)
    ]


# (agent_id, 议题, 极性, 论断类型, 数据源, 方法论, 前提数)
_CLAIM_SPEC = [
    ("fin_0",  "REVENUE_GROWTH",  +1, ClaimType.FACT, ["cninfo", "tushare"], ["dupont"], 3),
    ("fin_0",  "PROFIT_QUALITY",  +1, ClaimType.FACT, ["cninfo"], ["vertical_compare"], 2),
    ("fin_0",  "CASHFLOW",        +1, ClaimType.DIR,  ["cninfo"], ["cashflow_analysis"], 1),
    ("mkt_0",  "PRICE_MOVE",      +1, ClaimType.FACT, ["akshare"], ["event_study"], 2),
    ("mkt_0",  "VALUATION",       -1, ClaimType.DIR,  ["akshare", "baostock"], ["valuation"], 2),
    ("mkt_0",  "PEER_COMPARE",    +1, ClaimType.DIR,  ["sw_industry"], ["peer_compare"], 1),
    ("news_0", "EVENT_IMPACT",    +1, ClaimType.ATTR, ["cninfo", "cls"], ["causal_chain"], 2),
    ("news_0", "REVENUE_GROWTH",  -1, ClaimType.ATTR, ["cninfo", "cls"], ["cross_validate"], 2),
    ("mgmt_0", "MDA_STRATEGY",    +1, ClaimType.FACT, ["cninfo"], ["mda_compare"], 2),
    ("mgmt_0", "PATENT_RD",        0, ClaimType.FACT, ["cnipa", "cninfo"], ["patent_analysis"], 1),
    ("risk_0", "RISK_MATRIX",     -1, ClaimType.FACT, ["cninfo", "akshare"], ["risk_matrix"], 2),
    ("risk_0", "RISK_EVENT",      -1, ClaimType.DIR,  ["cls"], ["risk_quantification"], 1),
]


class MockGenerationBackend:
    """模块2 生成后端：按规格表产出 12 条占位论断（rho=0）。"""

    def generate_claims(self, team, company) -> list[Claim]:
        claims: list[Claim] = []
        for cid, (agent_id, topic, polarity, ctype, sources,
                  methods, n_prem) in enumerate(_CLAIM_SPEC, start=1):
            claims.append(Claim(
                claim_id=cid,
                agent_id=agent_id,
                premises=_make_premises(cid, sources, n_prem),
                conclusion=Conclusion(topic, polarity),
                claim_type=ctype,
                source_ids=list(sources),
                methods=list(methods),
                debate_round=0,
            ))
        return claims


class MockRevisionBackend:
    """模块4 修正后端：按缺陷类型确定性产出 2 个候选，新 id 顺延。"""

    def propose_candidates(self, claim, defect) -> list[Claim]:
        base_id = 1000 + claim.claim_id
        common = dict(
            agent_id=claim.agent_id,
            claim_type=claim.claim_type,
            methods=list(claim.methods),
        )
        if defect.value == "src":
            specs = [
                (claim.conclusion.topic, claim.conclusion.polarity,
                 ["cninfo"] + claim.source_ids, 3),
                (claim.conclusion.topic, claim.conclusion.polarity,
                 ["tushare"] + claim.source_ids, 2),
            ]
        elif defect.value == "infer":
            specs = [
                (claim.conclusion.topic, claim.conclusion.polarity,
                 claim.source_ids, len(claim.premises) + 2),
                (claim.conclusion.topic, claim.conclusion.polarity,
                 claim.source_ids, len(claim.premises) + 1),
            ]
        elif defect.value == "unver":
            specs = [
                (claim.conclusion.topic, claim.conclusion.polarity,
                 claim.source_ids + ["baostock"], len(claim.premises)),
                (claim.conclusion.topic, claim.conclusion.polarity,
                 claim.source_ids + ["tushare"], len(claim.premises)),
            ]
        else:  # rebut_missed：让步限定。候选 A 转中性（过 C3），B 保持反极性（被 C3 过滤）
            specs = [
                (claim.conclusion.topic, 0, claim.source_ids,
                 len(claim.premises)),
                (claim.conclusion.topic, claim.conclusion.polarity,
                 claim.source_ids, len(claim.premises)),
            ]

        candidates: list[Claim] = []
        for k, (topic, polarity, sources, n_prem) in enumerate(specs):
            cid = base_id + k
            candidates.append(Claim(
                claim_id=cid,
                premises=_make_premises(cid, list(sources), n_prem),
                conclusion=Conclusion(topic, polarity),
                source_ids=list(sources),
                debate_round=claim.debate_round,
                **common,
            ))
        return candidates
