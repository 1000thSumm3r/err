"""论断 -> 自然语言研报句子（展示层）。

只读取论断前提里的真实数值（按 evidence_key 识别），不修改五模块数学、不引入新数据。

适配 LLM 自由证据组合：专门渲染在所需证据齐全时产出更自然的句子；
证据不全则回退到 _generic_render，基于论断真实前提渲染，保证任何合法 Claim
都能出句且不崩溃、数值可追溯。
"""

from __future__ import annotations

from core.types import Claim

TOPIC_CN = {
    "REVENUE_GROWTH": "营收增长", "PROFIT_QUALITY": "盈利质量",
    "CASHFLOW": "现金流", "PRICE_MOVE": "股价变动", "VALUATION": "估值",
    "PEER_COMPARE": "同业比较", "BENCHMARK": "跑大盘",
    "EVENT_IMPACT": "事件冲击", "CAUSAL_CHAIN": "因果链",
    "MDA_STRATEGY": "MDA战略", "PATENT_RD": "专利研发",
    "THIRD_PARTY_VIEW": "三方评价", "RISK_MATRIX": "风险矩阵",
    "RISK_EVENT": "风险事件", "RISK_FORECAST": "风险预测",
}


def _evidence(claim: Claim) -> dict[str, object]:
    return {p.evidence_key: p.value for p in claim.premises
            if p.evidence_key is not None}


def _yi(v: float) -> str:
    return f"{v / 1e8:.2f}亿元"


def _pct(v: float) -> str:
    return f"{v * 100:.2f}%"


def _word(pol: int, up: str, down: str) -> str:
    return up if pol > 0 else down if pol < 0 else "持平"


# ---------------------------------------------------------------- 通用兜底

def _humanize_key(key: str) -> str:
    tail = key.split(":", 1)[1] if ":" in key else key
    return tail.replace(":", "·").replace("_", " ")


def _fmt_value(p) -> str:
    v = p.value
    if isinstance(v, str):
        return v
    if v is None:
        return "—"
    k = p.evidence_key or ""
    if "mda_length" in k:
        return f"{v:.0f}字"
    if "pdf_count" in k or "news_count" in k:
        return f"{v:.0f}"
    if "pe_ttm" in k:
        return f"{v:.1f}倍"
    if "return" in k or "vol" in k or "比例" in k:
        return _pct(v)
    if "收盘" in k:
        return f"{v:.2f}元"
    if abs(v) >= 1e7:
        return _yi(v)
    return f"{v:g}"


def _generic_render(claim: Claim) -> str:
    topic_cn = TOPIC_CN.get(claim.conclusion.topic, claim.conclusion.topic)
    facts = "；".join(f"{_humanize_key(p.evidence_key)} {_fmt_value(p)}"
                      for p in claim.premises)
    pol_word = {1: "整体偏正面", -1: "整体偏负面", 0: "整体中性"}[
        claim.conclusion.polarity]
    return f"【{topic_cn}】依据{facts}，{pol_word}。"


# ---------------------------------------------------------------- 专门渲染

def render_sentence(claim: Claim) -> str:
    try:
        specialized = _specialized(claim)
        if specialized:
            return specialized
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    return _generic_render(claim)


def _specialized(claim: Claim):
    ev = _evidence(claim)
    topic = claim.conclusion.topic
    pol = claim.conclusion.polarity

    if topic == "REVENUE_GROWTH":
        v24, v25 = ev.get("cninfo:营业收入:2024"), ev.get("cninfo:营业收入:2025")
        if v24 and v25:
            g = v25 / v24 - 1
            return (f"2025年公司营业总收入为{_yi(v25)}，同比"
                    f"{_word(pol, '增长', '下降')}{_pct(abs(g))}。")

    if topic == "PROFIT_QUALITY":
        v24, v25 = ev.get("cninfo:归母净利润:2024"), ev.get("cninfo:归母净利润:2025")
        if v24 and v25:
            g = v25 / v24 - 1
            return (f"2025年归母净利润为{_yi(v25)}，同比"
                    f"{_word(pol, '增长', '下降')}{_pct(abs(g))}。")

    if topic == "CASHFLOW":
        v = ev.get("cninfo:经营现金流净额:2025")
        if v is not None:
            return (f"2025年经营活动现金流量净额为{_yi(v)}，"
                    f"{'为正，现金回款稳健' if v > 0 else '为负，现金回款承压'}。")

    if topic == "PRICE_MOVE":
        c0 = ev.get("baostock:前复权收盘:2025-10-30")
        c1 = ev.get("baostock:前复权收盘:2026-10-30")
        if c0 and c1:
            r = c1 / c0 - 1
            return (f"近一年前复权股价由{c0:.2f}元变动至{c1:.2f}元，区间"
                    f"{_word(pol, '上涨', '下跌')}{_pct(abs(r))}。")

    if topic == "VALUATION":
        pe = ev.get("baostock:pe_ttm:2026-10-30")
        med = ev.get("baostock:pe_ttm:median5y")
        if pe is not None and med is not None:
            return (f"当前PE(TTM)为{pe:.1f}倍，近五年中位为{med:.1f}倍，"
                    f"估值相对历史{_word(pol, '偏低', '偏高')}。")

    if topic == "PEER_COMPARE":
        peer = ev.get("sw_industry:peer_pe_median:2026-10-30")
        if peer is not None:
            return (f"同行业可比公司PE中位数为{peer:.1f}倍，公司估值相对同业"
                    f"{_word(pol, '偏低', '偏高')}。")

    if topic == "BENCHMARK":
        sr = ev.get("baostock:stock_return:1y")
        br = ev.get("baostock:csi300_return:1y")
        if sr is not None and br is not None:
            return (f"近一年个股收益{_pct(sr)}，同期沪深300收益{_pct(br)}，"
                    f"{_word(pol, '跑赢', '跑输')}大盘。")

    if topic == "EVENT_IMPACT":
        p0 = next((v for k, v in ev.items() if k.startswith("baostock:事件日收盘")), None)
        p1 = next((v for k, v in ev.items() if k.startswith("baostock:窗口末日收盘")), None)
        if p0 and p1:
            r = p1 / p0 - 1
            return (f"事件窗口内股价由{p0:.2f}元变动至{p1:.2f}元，累计"
                    f"{_word(pol, '上涨', '下跌')}{_pct(abs(r))}，"
                    f"市场反应{_word(pol, '积极', '消极')}。")

    if topic == "MDA_STRATEGY":
        l24 = ev.get("cninfo:mda_length:2024")
        l25 = ev.get("cninfo:mda_length:2025")
        if l24 is not None and l25 is not None:
            return (f"2025年MD&A篇幅{l25:.0f}字，较2024年{l24:.0f}字"
                    f"{_word(pol, '增加', '减少')}，管理层叙述"
                    f"{_word(pol, '更充分', '有所收缩')}。")

    if topic == "THIRD_PARTY_VIEW":
        n = ev.get("broker_report:pdf_count")
        if n is not None:
            return (f"期内共有{n:.0f}份券商研报覆盖，第三方机构关注度"
                    f"{'较高' if n > 0 else '有限'}。")

    if topic == "RISK_MATRIX":
        v1 = ev.get("akshare:annualized_vol:1y")
        v5 = ev.get("akshare:annualized_vol:5y")
        if v1 is not None and v5 is not None:
            return (f"近一年年化波动率{_pct(v1)}，近五年整体{_pct(v5)}，"
                    f"波动水平{_word(-pol, '下降', '上升')}。")

    if topic == "RISK_EVENT":
        n = ev.get("cls:negative_news_count")
        if n is not None:
            return (f"监测到{n:.0f}条负面/风险类新闻，"
                    f"{'存在' if n > 0 else '暂无'}明显事件性风险信号。")

    return None
