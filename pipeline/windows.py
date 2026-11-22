"""时间窗配置与窗口统计。

把“近 1/3/6 月、1/3/5 年、上市以来”抽象为可配置窗口；窗口在确定性
代码层完成统计，只把结果交给智能体，避免把长序列直接塞进 prompt。
统计函数与 core/local_data.py 同口径，纯标准库实现。
"""

from __future__ import annotations

import math
import statistics
from datetime import date, datetime
from typing import Optional

ANALYSIS_END = "2026-10-30"

# 窗口名 -> 日历月数；None 表示上市以来（全期）。
WINDOW_MONTHS: dict[str, Optional[int]] = {
    "1m": 1, "3m": 3, "6m": 6,
    "1y": 12, "3y": 36, "5y": 60,
    "all": None,
}


def _add_months(d: date, months: int) -> date:
    total = d.year * 12 + (d.month - 1) - months
    y, mo = total // 12, total % 12 + 1
    last_day = (date(y + 1, 1, 1) - date(y, mo, 1)).days if mo == 12 \
        else (date(y, mo + 1, 1) - date(y, mo, 1)).days
    return date(y, mo, min(d.day, last_day))


def window_start(end_iso: str, months: Optional[int]) -> Optional[str]:
    """返回窗口起点 ISO；months=None 表示不限制（返回 None）。"""
    if months is None:
        return None
    d = datetime.strptime(end_iso, "%Y-%m-%d").date()
    return _add_months(d, months).isoformat()


def slice_window(records: list[dict], start_iso: Optional[str],
                 end_iso: str, date_key: str = "date") -> list[dict]:
    """按标准 ISO 日期字典序切出 [start, end] 内记录；start=None 不设下界。"""
    out = []
    for r in records:
        d = r.get(date_key)
        if d is None:
            continue
        if (start_iso is None or d >= start_iso) and d <= end_iso:
            out.append(r)
    return out


# ---------------------------------------------------------------- 窗口统计
def _closes(records: list[dict]) -> list[float]:
    return [r["close"] for r in records if r.get("close") is not None]


def period_return(records: list[dict]) -> Optional[float]:
    c = _closes(records)
    if len(c) < 2 or not c[0]:
        return None
    return c[-1] / c[0] - 1.0


def cagr(records: list[dict]) -> Optional[float]:
    c = _closes(records)
    if len(c) < 2 or not c[0]:
        return None
    days = (datetime.strptime(records[-1]["date"], "%Y-%m-%d")
            - datetime.strptime(records[0]["date"], "%Y-%m-%d")).days
    years = max(days / 365.25, 1e-9)
    return (c[-1] / c[0]) ** (1.0 / years) - 1.0


def annualized_volatility(records: list[dict]) -> Optional[float]:
    c = _closes(records)
    if len(c) < 3:
        return None
    rets = [c[i] / c[i - 1] - 1.0 for i in range(1, len(c))]
    return statistics.pstdev(rets) * math.sqrt(252)


def max_drawdown(records: list[dict]) -> Optional[float]:
    c = _closes(records)
    if len(c) < 2:
        return None
    peak, mdd = c[0], 0.0
    for px in c:
        peak = max(peak, px)
        mdd = min(mdd, px / peak - 1.0)
    return mdd


def window_stats(records: list[dict]) -> dict[str, Optional[float]]:
    """一次性返回一个窗口的常用统计量。"""
    return {
        "period_return": period_return(records),
        "cagr": cagr(records),
        "annualized_vol": annualized_volatility(records),
        "max_drawdown": max_drawdown(records),
    }
