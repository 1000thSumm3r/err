"""证据包构建器：grounded 生成的"唯一可引用事实层"。

职责
    从 LocalDataProvider 为每个角色构造证据包：所有可被 LLM 引用的数值都带
    全局唯一 evidence_key 与真实 value，LLM 只能在这些 key 内组织前提，
    从而在工程上保证"模型不造数"，后置校验见 experiments/llm_backend.py。

设计要点
    * value 与原始文件严格一致：财务为"元"，比例为小数（×100 得百分比），
      价格为"元/股"。prompt 中告知换算关系，由模型负责表达，不在这里改写。
    * 派生量（区间收益、中位数、年化波动）复用 LocalDataProvider 的静态方法，
      与已验证的规则后端 rule_backend 同口径，保证两条路径可对比。
    * 本地缺失源（tushare/cnipa/qcc/supply_chain）不产生证据项。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from core.local_data import LocalDataProvider
from core.module1_agents import TEMPLATES
from core.types import ClaimType, Company, Role

# 分析窗口（数据截止 2026-10-30），与 rule_backend 一致。
END = "2026-10-30"
YEAR_START = "2025-10-30"
FIVE_YEAR_START = "2021-10-30"


@dataclass(frozen=True)
class EvidenceItem:
    """一条可引用证据：键唯一、值真实。"""
    evidence_key: str
    source: str
    label: str
    value: float
    unit: str


@dataclass
class EvidencePacket:
    """某角色针对某公司的证据包及其输出边界。"""
    role: Role
    company: Company
    evidence: list[EvidenceItem]

    @property
    def key_set(self) -> set[str]:
        return {e.evidence_key for e in self.evidence}

    @property
    def value_map(self) -> dict[str, float]:
        return {e.evidence_key: e.value for e in self.evidence}

    @property
    def allowed_sources(self) -> set[str]:
        return {e.source for e in self.evidence}

    def to_prompt_dict(self) -> dict:
        """喂给 LLM 的精简 JSON（含边界与证据清单）。"""
        tpl = TEMPLATES[self.role]
        return {
            "role": self.role.value,
            "company": {"code": self.company.code, "name": self.company.name,
                        "industry": self.company.industry},
            "allowed_topics": sorted(tpl.allowed_topics),
            "allowed_claim_types": sorted(t.value for t in tpl.allowed_claim_types),
            "methods": sorted(tpl.methods),
            "unit_note": "金额单位为元（1亿元=100000000元）；比例为小数"
                         "（乘100为百分比）；价格单位为元/股。",
            "evidence": [
                {"evidence_key": e.evidence_key, "source": e.source,
                 "label": e.label, "value": e.value, "unit": e.unit}
                for e in self.evidence],
        }


def _parse_news_date(raw: str) -> str:
    head = raw.split()[0]
    fmt = "%Y-%m-%d" if "-" in head else "%Y/%m/%d"
    return datetime.strptime(head, fmt).strftime("%Y-%m-%d")


class EvidencePacketBuilder:
    """依据角色装配证据包。"""

    def __init__(self, provider: LocalDataProvider) -> None:
        self.dp = provider

    def build(self, company: Company, role: Role) -> EvidencePacket:
        items = {
            Role.FIN: self._fin,
            Role.MKT: self._mkt,
            Role.NEWS: self._news,
            Role.MGMT: self._mgmt,
            Role.RISK: self._risk,
        }[role](company)
        return EvidencePacket(role, company, items)

    # ---- 财务（cninfo）----
    def _fin(self, c: Company) -> list[EvidenceItem]:
        out: list[EvidenceItem] = []
        k24, rev24 = self.dp.revenue(c, 2024)
        k25, rev25 = self.dp.revenue(c, 2025)
        if rev24 is not None:
            out.append(EvidenceItem("cninfo:营业收入:2024", "cninfo",
                                    f"2024年{k24}", rev24, "元"))
        if rev25 is not None:
            out.append(EvidenceItem("cninfo:营业收入:2025", "cninfo",
                                    f"2025年{k25}", rev25, "元"))
        nk24, np24 = self.dp.net_profit(c, 2024)
        nk25, np25 = self.dp.net_profit(c, 2025)
        if np24 is not None:
            out.append(EvidenceItem("cninfo:归母净利润:2024", "cninfo",
                                    f"2024年{nk24}", np24, "元"))
        if np25 is not None:
            out.append(EvidenceItem("cninfo:归母净利润:2025", "cninfo",
                                    f"2025年{nk25}", np25, "元"))
        ocf = self.dp.operating_cashflow(c, 2025)
        if ocf is not None:
            out.append(EvidenceItem("cninfo:经营现金流净额:2025", "cninfo",
                                    "2025年经营活动产生的现金流量净额",
                                    ocf, "元"))
        return out

    # ---- 市场（baostock/sw_industry）----
    def _mkt(self, c: Company) -> list[EvidenceItem]:
        out: list[EvidenceItem] = []
        price = self.dp.price_daily(c)
        c0 = self.dp.close_on_or_before(price, YEAR_START)
        c1 = self.dp.close_on_or_before(price, END)
        ret = self.dp.window_return(price, YEAR_START, END)
        if c0:
            out.append(EvidenceItem(f"baostock:前复权收盘:{YEAR_START}",
                                    "baostock", "近一年期初前复权收盘价",
                                    c0["close"], "元/股"))
        if c1:
            out.append(EvidenceItem(f"baostock:前复权收盘:{END}", "baostock",
                                    "近一年期末前复权收盘价", c1["close"], "元/股"))
        if ret is not None:
            out.append(EvidenceItem("baostock:stock_return:1y", "baostock",
                                    "个股近一年区间收益率", ret, "小数"))

        val = self.dp.valuation_daily(c)
        pe_now = self.dp.close_on_or_before(val, END)
        pe_hist = [r["pe_ttm"] for r in val
                   if r["date"] >= FIVE_YEAR_START and r["pe_ttm"] is not None]
        if pe_now:
            out.append(EvidenceItem(f"baostock:pe_ttm:{END}", "baostock",
                                    "当前PE(TTM)", pe_now["pe_ttm"], "倍"))
        if pe_hist:
            import statistics
            med = statistics.median(pe_hist)
            out.append(EvidenceItem("baostock:pe_ttm:median5y", "baostock",
                                    "近五年PE(TTM)中位数", med, "倍"))

        code = c.code
        rows = self.dp.peer_valuation()
        mine = next((r for r in rows if r["code"] == code), None)
        peers = [r for r in rows if r["code"] != code and r["pe_ttm"] is not None]
        if mine and peers:
            import statistics
            peer_med = statistics.median([r["pe_ttm"] for r in peers])
            out.append(EvidenceItem(f"sw_industry:peer_pe_median:{END}",
                                    "sw_industry", "可比公司PE(TTM)中位数",
                                    peer_med, "倍"))

        bench = self.dp.benchmark()
        br = self.dp.window_return(bench, YEAR_START, END)
        if br is not None:
            out.append(EvidenceItem("baostock:csi300_return:1y", "baostock",
                                    "沪深300近一年收益率", br, "小数"))
        return out

    # ---- 新闻事件（cls/baostock）----
    def _news(self, c: Company) -> list[EvidenceItem]:
        out: list[EvidenceItem] = []
        news = self.dp.news(c)
        price = self.dp.price_daily(c)
        for item in news:
            pub = _parse_news_date(item["发布时间（北京时间）"])
            idx = next((i for i, r in enumerate(price) if r["date"] >= pub), None)
            if idx is None or idx + 1 >= len(price):
                continue
            end_idx = min(idx + 3, len(price) - 1)
            p0, p1 = price[idx], price[end_idx]
            win_ret = p1["close"] / p0["close"] - 1.0
            out.append(EvidenceItem("cls:news:title", "cls",
                                    "事件新闻标题（原文）", item["标题"], "文本"))
            out.append(EvidenceItem(f"baostock:事件日收盘:{pub}", "baostock",
                                    f"事件日({pub})收盘价", p0["close"], "元/股"))
            out.append(EvidenceItem(
                f"baostock:窗口末日收盘:{p1['date']}", "baostock",
                f"事件窗口末日({p1['date']})收盘价", p1["close"], "元/股"))
            out.append(EvidenceItem("baostock:event_window_return", "baostock",
                                    "事件窗口累计收益率", win_ret, "小数"))
            break
        return out

    # ---- 管理（cninfo/broker_report）----
    def _mgmt(self, c: Company) -> list[EvidenceItem]:
        t24, t25 = self.dp.mda_text(c, 2024), self.dp.mda_text(c, 2025)
        n_rep = len(self.dp.broker_reports(c))
        return [
            EvidenceItem("cninfo:mda_length:2024", "cninfo",
                         "2024年MD&A篇幅", float(len(t24)), "字"),
            EvidenceItem("cninfo:mda_length:2025", "cninfo",
                         "2025年MD&A篇幅", float(len(t25)), "字"),
            EvidenceItem("broker_report:pdf_count", "broker_report",
                         "券商研报覆盖份数", float(n_rep), "份"),
        ]

    # ---- 风险（akshare/cls）----
    def _risk(self, c: Company) -> list[EvidenceItem]:
        price = self.dp.price_daily(c)
        v1 = self.dp.annualized_volatility(price, YEAR_START, END)
        v5 = self.dp.annualized_volatility(price, FIVE_YEAR_START, END)
        neg = sum(1 for n in self.dp.news(c)
                  if any(w in n.get("标题", "")
                         for w in ("风险", "下滑", "下调", "违规")))
        out: list[EvidenceItem] = []
        if v1 is not None:
            out.append(EvidenceItem("akshare:annualized_vol:1y", "akshare",
                                    "近一年年化波动率", v1, "小数"))
        if v5 is not None:
            out.append(EvidenceItem("akshare:annualized_vol:5y", "akshare",
                                    "近五年年化波动率", v5, "小数"))
        out.append(EvidenceItem("cls:negative_news_count", "cls",
                                "负面/风险类新闻条数", float(neg), "条"))
        return out


def build_all_packets(provider: LocalDataProvider,
                      company: Company) -> dict[Role, EvidencePacket]:
    """为一家公司装配全部五角色证据包。"""
    builder = EvidencePacketBuilder(provider)
    return {role: builder.build(company, role) for role in Role}
