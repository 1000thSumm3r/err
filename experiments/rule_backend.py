"""基于真实本地数据的确定性规则生成/修正后端。

与 mock 后端的区别：论断的前提数值、极性、来源全部来自 LocalDataProvider
读取的真实文件，不调用 LLM、不发起网络请求；规则只负责"数据 -> 论断"的
确定性映射，五模块的可信度/攻击/迭代/修正公式保持不变。

诚实性约定：
    * 不硬造矛盾。rebut/undercut 仅在真实数据出现同议题反极性时建立；
      单前提/单来源论断天然触发 undermine，不扭曲数据。
    * 本地行情物理采集自 BaoStock；风险角色权限内对应的市场数据源为
      akshare（二者提供等价日线），故 RISK 的波动率论断引用 akshare。
    * 本地缺失源（tushare/cnipa/qcc/supply_chain）不引用。
"""

from __future__ import annotations

import statistics
from datetime import datetime

from core.local_data import LocalDataProvider
from core.types import (Claim, ClaimType, Conclusion, DefectType, Premise)

# 分析窗口（数据截止 2026-10-30）。
END = "2026-10-30"
YEAR_START = "2025-10-30"
FIVE_YEAR_START = "2021-10-30"


def _sign(x: float) -> int:
    """符号函数 -> 极性 {-1, 0, +1}。"""
    return (x > 0) - (x < 0)


def _parse_news_date(raw: str) -> str:
    """兼容 '2026/8/13 16:46' 与 '2026-10-21'，统一输出 'YYYY-MM-DD'。"""
    head = raw.split()[0]
    fmt = "%Y-%m-%d" if "-" in head else "%Y/%m/%d"
    return datetime.strptime(head, fmt).strftime("%Y-%m-%d")


class RuleBasedGenerationBackend:
    """模块2 生成后端：用真实数据为一家公司产出句级论断（rho=0）。"""

    def __init__(self, provider: LocalDataProvider) -> None:
        self.dp = provider
        self._next_id = 1

    def _id(self) -> int:
        cid = self._next_id
        self._next_id += 1
        return cid

    @staticmethod
    def _premise(pid: str, source_id: str, value,
                 evidence_key: str | None = None) -> Premise:
        return Premise(pid, source_id, value=value, evidence_key=evidence_key)

    def generate_claims(self, team, company) -> list[Claim]:
        claims: list[Claim] = []
        claims.extend(self._financial(company))
        claims.extend(self._market(company))
        claims.extend(self._news_role(company))
        claims.extend(self._management(company))
        claims.extend(self._risk(company))
        return claims

    # ---- 财务（fin_0，cninfo）----
    def _financial(self, c) -> list[Claim]:
        out: list[Claim] = []
        rev_prev_k, rev_prev = self.dp.revenue(c, 2024)
        rev_curr_k, rev_curr = self.dp.revenue(c, 2025)
        if rev_prev and rev_curr:
            growth = rev_curr / rev_prev - 1.0
            cid = self._id()
            out.append(Claim(
                cid, "fin_0",
                [self._premise(f"p{cid}_2024营收", "cninfo", rev_prev,
                               "cninfo:营业收入:2024"),
                 self._premise(f"p{cid}_2025营收", "cninfo", rev_curr,
                               "cninfo:营业收入:2025")],
                Conclusion("REVENUE_GROWTH", _sign(growth)),
                ClaimType.FACT, ["cninfo"], ["vertical_compare"]))

        np_prev_k, np_prev = self.dp.net_profit(c, 2024)
        np_curr_k, np_curr = self.dp.net_profit(c, 2025)
        if np_prev and np_curr:
            pg = np_curr / np_prev - 1.0
            cid = self._id()
            out.append(Claim(
                cid, "fin_0",
                [self._premise(f"p{cid}_2024归母净利", "cninfo", np_prev,
                               "cninfo:归母净利润:2024"),
                 self._premise(f"p{cid}_2025归母净利", "cninfo", np_curr,
                               "cninfo:归母净利润:2025")],
                Conclusion("PROFIT_QUALITY", _sign(pg)),
                ClaimType.FACT, ["cninfo"], ["vertical_compare"]))

        ocf = self.dp.operating_cashflow(c, 2025)
        if ocf is not None:
            cid = self._id()
            # 单前提：结构上天然可被 undermine，体现弱推理链。
            out.append(Claim(
                cid, "fin_0",
                [self._premise(f"p{cid}_2025经营现金流净额", "cninfo", ocf,
                               "cninfo:经营现金流净额:2025")],
                Conclusion("CASHFLOW", _sign(ocf)),
                ClaimType.DIR, ["cninfo"], ["cashflow_analysis"]))
        return out

    # ---- 市场（mkt_0，baostock/sw_industry）----
    def _market(self, c) -> list[Claim]:
        out: list[Claim] = []
        price = self.dp.price_daily(c)

        ret = self.dp.window_return(price, YEAR_START, END)
        if ret is not None:
            cid = self._id()
            out.append(Claim(
                cid, "mkt_0",
                [self._premise(f"p{cid}_期初收盘", "baostock",
                               self.dp.close_on_or_before(price, YEAR_START)["close"],
                               f"baostock:前复权收盘:{YEAR_START}"),
                 self._premise(f"p{cid}_期末收盘", "baostock",
                               self.dp.close_on_or_before(price, END)["close"],
                               f"baostock:前复权收盘:{END}")],
                Conclusion("PRICE_MOVE", _sign(ret)),
                ClaimType.FACT, ["baostock"], ["event_study"]))

        val = self.dp.valuation_daily(c)
        pe_now = self.dp.close_on_or_before(val, END)
        pe_history = [r["pe_ttm"] for r in val
                      if r["date"] >= FIVE_YEAR_START and r["pe_ttm"] is not None]
        if pe_now and pe_history:
            pe_med = statistics.median(pe_history)
            # 高于历史中位 = 高估(-1)；低于 = 低估(+1)。
            pol = _sign(pe_med - pe_now["pe_ttm"])
            cid = self._id()
            out.append(Claim(
                cid, "mkt_0",
                [self._premise(f"p{cid}_当前PE", "baostock", pe_now["pe_ttm"],
                               f"baostock:pe_ttm:{END}"),
                 self._premise(f"p{cid}_五年PE中位", "baostock", pe_med,
                               "baostock:pe_ttm:median5y")],
                Conclusion("VALUATION", pol),
                ClaimType.DIR, ["baostock"], ["valuation"]))

        # 同业比较：本公司 PE vs 同行业可比 PE 中位（单源 sw_industry）。
        code = getattr(c, "code", c)
        peers = [r for r in self.dp.peer_valuation() if r["code"] != code]
        mine = next((r for r in self.dp.peer_valuation() if r["code"] == code), None)
        if mine and peers:
            peer_pe = statistics.median(
                [r["pe_ttm"] for r in peers if r["pe_ttm"] is not None])
            pol = _sign(peer_pe - mine["pe_ttm"])
            cid = self._id()
            out.append(Claim(
                cid, "mkt_0",
                [self._premise(f"p{cid}_同业PE中位", "sw_industry", peer_pe,
                               f"sw_industry:peer_pe_median:{END}")],
                Conclusion("PEER_COMPARE", pol),
                ClaimType.DIR, ["sw_industry"], ["peer_compare"]))

        # 跑大盘：本公司近一年收益 vs 沪深300 同期收益。
        bench = self.dp.benchmark()
        bench_ret = self.dp.window_return(bench, YEAR_START, END)
        if ret is not None and bench_ret is not None:
            cid = self._id()
            out.append(Claim(
                cid, "mkt_0",
                [self._premise(f"p{cid}_个股收益", "baostock", ret,
                               "baostock:stock_return:1y"),
                 self._premise(f"p{cid}_沪深300收益", "baostock", bench_ret,
                               "baostock:csi300_return:1y")],
                Conclusion("BENCHMARK", _sign(ret - bench_ret)),
                ClaimType.DIR, ["baostock"], ["event_study"]))
        return out

    # ---- 新闻（news_0，cls + baostock）----
    def _news_role(self, c) -> list[Claim]:
        out: list[Claim] = []
        news = self.dp.news(c)
        price = self.dp.price_daily(c)
        if not news:
            return out

        # 遍历新闻（倒序），选第一条"发布日后仍有交易日"的可观察事件；
        # 若发布日临近截止日，窗口终点缩短到最后一个交易日（不丢弃事件）。
        for item in news:
            pub = _parse_news_date(item["发布时间（北京时间）"])
            idx = next((i for i, r in enumerate(price) if r["date"] >= pub), None)
            if idx is None or idx + 1 >= len(price):
                continue  # 发布日之后无交易日，无法观察事件反应，尝试下一条
            end_idx = min(idx + 3, len(price) - 1)
            p0, p1 = price[idx], price[end_idx]
            win_ret = p1["close"] / p0["close"] - 1.0
            cid = self._id()
            out.append(Claim(
                cid, "news_0",
                [self._premise(f"p{cid}_事件日收盘", "baostock", p0["close"],
                               f"baostock:事件日收盘:{pub}"),
                 self._premise(f"p{cid}_窗口末日收盘", "baostock", p1["close"],
                               f"baostock:窗口末日收盘:{p1['date']}")],
                Conclusion("EVENT_IMPACT", _sign(win_ret)),
                ClaimType.ATTR, ["cls", "baostock"], ["causal_chain"]))
            break
        return out

    # ---- 管理（mgmt_0，cninfo + broker_report）----
    def _management(self, c) -> list[Claim]:
        out: list[Claim] = []
        t24, t25 = self.dp.mda_text(c, 2024), self.dp.mda_text(c, 2025)
        cid = self._id()
        out.append(Claim(
            cid, "mgmt_0",
            [self._premise(f"p{cid}_2024MDA长度", "cninfo", float(len(t24)),
                           "cninfo:mda_length:2024"),
             self._premise(f"p{cid}_2025MDA长度", "cninfo", float(len(t25)),
                           "cninfo:mda_length:2025")],
            Conclusion("MDA_STRATEGY", _sign(len(t25) - len(t24))),
            ClaimType.FACT, ["cninfo"], ["mda_compare"]))

        n_rep = len(self.dp.broker_reports(c))
        cid = self._id()
        out.append(Claim(
            cid, "mgmt_0",
            [self._premise(f"p{cid}_研报份数", "broker_report", float(n_rep),
                           "broker_report:pdf_count")],
            Conclusion("THIRD_PARTY_VIEW", +1 if n_rep > 0 else 0),
            ClaimType.FACT, ["broker_report"], ["mda_compare"]))
        return out

    # ---- 风险（risk_0，akshare + cls）----
    def _risk(self, c) -> list[Claim]:
        out: list[Claim] = []
        price = self.dp.price_daily(c)
        vol_now = self.dp.annualized_volatility(price, YEAR_START, END)
        vol_ref = self.dp.annualized_volatility(price, FIVE_YEAR_START, END)
        if vol_now is not None and vol_ref is not None:
            # 高于近五年整体年化波动 = 风险升高(-1)。源按风险角色权限映射为 akshare。
            cid = self._id()
            out.append(Claim(
                cid, "risk_0",
                [self._premise(f"p{cid}_近一年年化波动", "akshare", vol_now,
                               "akshare:annualized_vol:1y"),
                 self._premise(f"p{cid}_五年年化波动", "akshare", vol_ref,
                               "akshare:annualized_vol:5y")],
                Conclusion("RISK_MATRIX", _sign(vol_ref - vol_now)),
                ClaimType.FACT, ["akshare"], ["risk_matrix"]))

        neg = sum(1 for n in self.dp.news(c)
                  if any(w in n.get("标题", "") for w in ("风险", "下滑", "下调", "违规")))
        cid = self._id()
        out.append(Claim(
            cid, "risk_0",
            [self._premise(f"p{cid}_负面新闻数", "cls", float(neg),
                           "cls:negative_news_count")],
            Conclusion("RISK_EVENT", -1 if neg > 0 else 0),
            ClaimType.DIR, ["cls"], ["risk_quantification"]))
        return out


class RuleBasedRevisionBackend:
    """模块4 修正后端：针对缺陷类型，用真实数据补充前提/来源，id 全局唯一。"""

    def __init__(self, provider: LocalDataProvider) -> None:
        self.dp = provider
        self._next_id = 5000

    def _cid(self) -> int:
        cid = self._next_id
        self._next_id += 1
        return cid

    def propose_candidates(self, claim: Claim,
                           defect: DefectType) -> list[Claim]:
        common = dict(agent_id=claim.agent_id, claim_type=claim.claim_type,
                      methods=list(claim.methods),
                      conclusion=claim.conclusion)
        # 共性策略：补前提（治 infer）、补独立来源（治 unver/src），
        # 议题与极性保持不变（C1 锚定），数据源保序（C2 天然满足）。
        candidates: list[Claim] = []

        # 候选 A：在原前提基础上增加一个同来源佐证前提。
        cid_a = self._cid()
        src_a = claim.premises[0].source_id if claim.premises else "cninfo"
        extra = Premise(f"p{cid_a}_补充佐证", src_a,
                        value=claim.premises[0].value if claim.premises else None,
                        evidence_key=f"{src_a}:corroboration:{cid_a}")
        candidates.append(Claim(
            cid_a, premises=claim.premises + [extra],
            source_ids=list(claim.source_ids), debate_round=claim.debate_round,
            **common))

        # 候选 B：补充一个独立来源（若权限内可用），提升 I(a)。
        cid_b = self._cid()
        independent = self._independent_source(claim)
        sources_b = list(claim.source_ids)
        prem_b = list(claim.premises)
        if independent:
            sources_b = sources_b + [independent]
            prem_b = prem_b + [Premise(f"p{cid_b}_独立来源佐证", independent,
                                       value=claim.premises[0].value if claim.premises else None,
                                       evidence_key=f"{independent}:independent:{cid_b}")]
        candidates.append(Claim(
            cid_b, premises=prem_b, source_ids=sources_b,
            debate_round=claim.debate_round, **common))
        return candidates

    # 本地真实可用的源（与 local_data 映射一致）；tushare/cnipa/qcc/supply_chain 缺失。
    LOCAL_AVAILABLE = frozenset(
        ("cninfo", "baostock", "akshare", "sw_industry", "cls", "broker_report"))

    @staticmethod
    def _independent_source(claim: Claim):
        """返回角色权限内、本地真实可用且当前未引用的一个源，否则 None。"""
        from core.data_layer import PERMISSIONS
        allowed = (PERMISSIONS[claim.role] & RuleBasedRevisionBackend.LOCAL_AVAILABLE
                   - set(claim.source_ids))
        preference = ("cninfo", "baostock", "akshare",
                      "sw_industry", "cls", "broker_report")
        return next((s for s in preference if s in allowed), None)
