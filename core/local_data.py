"""本地真实数据适配层：读取已落盘的 CSV/TXT，不联网、不依赖 pandas。

职责（与数据来源解耦，五模块数学逻辑不感知文件格式）：
    发现 5 家公司目录，按统一接口提供财务/行情/估值/公告/新闻/MD&A/
    宏观/申万/指数等真实数据切片；并实现 data_layer.DataProvider 协议。

真实文件 -> 抽象数据源 id 的映射（与 SOURCE_REGISTRY 对齐）：
    财务三表/原始财报/公告/MD&A/基本面   -> cninfo
    行情/估值/沪深300                    -> baostock（文件标注 BaoStock）
    宏观指标                             -> akshare （文件标注 AkShare）
    申万行业/可比公司                    -> sw_industry
    新闻元数据                           -> cls
    券商研报 PDF                         -> broker_report
本地缺失的理论源（tushare/cnipa/qcc/supply_chain）不在此注册，
论断只引用权限内真实存在的源，单源劣势由定义6 的 I(a) 自然体现。

编码：全部 CSV 为 utf-8-sig；MD&A TXT 为 utf-8。
"""

from __future__ import annotations

import csv
import os
import statistics
from pathlib import Path
from typing import Optional

# 数据根目录：允许环境变量覆盖，默认指向本机真实数据目录。
DEFAULT_DATA_ROOT = Path(
    r"D:\微信\xwechat_files\wxid_qaahc80cehbz22_dbc5\msg\file"
    r"\2026-11\data\data"
)

# 财务科目回退顺序（招商银行等金融企业科目命名不同）。
REVENUE_KEYS = ("营业总收入", "营业收入")
NET_PROFIT_KEYS = ("归属于母公司所有者的净利润", "归属于母公司的净利润", "净利润")
OPERATING_CASHFLOW_KEY = "经营活动产生的现金流量净额"


def _to_float(value: Optional[str]) -> Optional[float]:
    """空字符串/None -> None；其余转 float，失败返回 None。"""
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _first_present(row: dict[str, Optional[float]], keys: tuple[str, ...]
                   ) -> tuple[Optional[str], Optional[float]]:
    """按回退顺序返回第一个存在且非空的 (科目名, 值)。"""
    for key in keys:
        if key in row and row[key] is not None:
            return key, row[key]
    return None, None


class LocalDataProvider:
    """读取本地真实数据的 DataProvider 实现。"""

    def __init__(self, data_root: Optional[str | Path] = None) -> None:
        root = data_root or os.environ.get("ARGMIN_DATA_ROOT") or DEFAULT_DATA_ROOT
        self.root = Path(root)
        if not self.root.exists():
            raise FileNotFoundError(f"数据根目录不存在: {self.root}")

        # 公司目录：{代码: 目录路径}，目录命名为 "代码_名称"。
        self.company_dirs: dict[str, Path] = {
            p.name.split("_")[0]: p
            for p in self.root.iterdir()
            if p.is_dir() and "_" in p.name
        }

    # ------------------------------------------------------------ 基础读取
    @staticmethod
    def _read_csv_rows(path: Path) -> list[dict[str, str]]:
        """读取 CSV 为字典行列表（utf-8-sig）。"""
        with open(path, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def _read_wide_statement(self, path: Path) -> dict[str, Optional[float]]:
        """财务宽表（表头+1 数据行）-> {科目: float}。"""
        rows = self._read_csv_rows(path)
        if not rows:
            return {}
        return {k: _to_float(v) for k, v in rows[0].items() if k != "报告日"}

    def _cdir(self, company) -> Path:
        """按 Company 对象或代码定位公司目录。"""
        code = getattr(company, "code", company)
        if code not in self.company_dirs:
            raise KeyError(f"本地无公司目录: {code}")
        return self.company_dirs[code]

    # ------------------------------------------------------------ 财务（L0）
    def financial_statement(self, company, year: int, kind: str
                            ) -> dict[str, Optional[float]]:
        """读取某年年报三表之一；kind in {利润表, 现金流量表, 资产负债表}。"""
        path = self._cdir(company) / "财务报表" / f"{year}年报_{kind}.csv"
        return self._read_wide_statement(path)

    def annual_years(self, company) -> list[int]:
        """该公司可用的年报年份（升序）。"""
        fin = self._cdir(company) / "财务报表"
        return sorted(int(p.name[:4]) for p in fin.glob("*年报_利润表.csv"))

    def revenue(self, company, year: int) -> tuple[Optional[str], Optional[float]]:
        row = self.financial_statement(company, year, "利润表")
        return _first_present(row, REVENUE_KEYS)

    def net_profit(self, company, year: int) -> tuple[Optional[str], Optional[float]]:
        row = self.financial_statement(company, year, "利润表")
        return _first_present(row, NET_PROFIT_KEYS)

    def operating_cashflow(self, company, year: int) -> Optional[float]:
        row = self.financial_statement(company, year, "现金流量表")
        return row.get(OPERATING_CASHFLOW_KEY)

    # ------------------------------------------------------------ 行情/估值（L1）
    def price_daily(self, company) -> list[dict[str, object]]:
        """前复权日线：date + OHLCV（数值已转 float）。"""
        path = self._cdir(company) / "行情" / "日线_前复权_20261030.csv"
        return self._parse_daily(path, ("open", "high", "low", "close",
                                        "volume", "amount"))

    def valuation_daily(self, company) -> list[dict[str, object]]:
        """日频估值：date + pe/pb/ps/市值/股息率。"""
        path = self._cdir(company) / "估值_交易日日频.csv"
        return self._parse_daily(path, ("pe_ttm", "pb_mrq", "ps_ttm",
                                        "total_mv_cny",
                                        "dividend_yield_ttm_pct"))

    @staticmethod
    def _parse_daily(path: Path, numeric_cols: tuple[str, ...]
                     ) -> list[dict[str, object]]:
        out: list[dict[str, object]] = []
        for raw in LocalDataProvider._read_csv_rows(path):
            rec: dict[str, object] = {"date": raw["date"]}
            for col in numeric_cols:
                rec[col] = _to_float(raw.get(col))
            out.append(rec)
        return out

    # ------------------------------------------------------------ 公告/新闻（L0/L3）
    def announcements(self, company) -> list[dict[str, str]]:
        path = self._cdir(company) / "公告清单_20261030.csv"
        return self._read_csv_rows(path)

    def news(self, company) -> list[dict[str, str]]:
        path = self._cdir(company) / "新闻元数据_财联社.csv"
        return self._read_csv_rows(path)

    def business_composition(self, company) -> list[dict[str, object]]:
        """主营构成：业务/收入/占比/毛利率（占比与毛利率为小数）。"""
        path = self._cdir(company) / "基本面" / "主营构成.csv"
        out = []
        for raw in self._read_csv_rows(path):
            out.append({
                "name": raw.get("主营构成"),
                "revenue": _to_float(raw.get("主营收入")),
                "revenue_share": _to_float(raw.get("收入比例")),
                "gross_margin": _to_float(raw.get("毛利率")),
                "report_date": raw.get("报告日期"),
            })
        return out

    # ------------------------------------------------------------ MD&A / 研报
    def mda_text(self, company, year: int) -> str:
        path = self._cdir(company) / "MD&A" / f"{year}年报_MDA.txt"
        return path.read_text(encoding="utf-8")

    def broker_reports(self, company) -> list[Path]:
        d = self._cdir(company) / "研报_模板"
        return sorted(d.glob("*.pdf")) if d.exists() else []

    # ------------------------------------------------------------ 宏观/申万/指数
    def macro(self, indicator: str) -> list[dict[str, str]]:
        """indicator in {GDP, CPI, M2, PMI, 社融}。"""
        path = self.root / "宏观" / "截止20261030可用" / f"{indicator}.csv"
        return self._read_csv_rows(path)

    def peer_valuation(self) -> list[dict[str, object]]:
        """可比公司估值快照（2026-10-30）。"""
        path = self.root / "申万行业" / "可比公司估值_20261030.csv"
        out = []
        for raw in self._read_csv_rows(path):
            out.append({
                "industry": raw.get("行业"),
                "code": raw.get("证券代码"),
                "name": raw.get("证券名称"),
                "pe_ttm": _to_float(raw.get("PE_TTM")),
                "pb_mrq": _to_float(raw.get("PB_MRQ")),
                "close": _to_float(raw.get("收盘价")),
            })
        return out

    def benchmark(self) -> list[dict[str, object]]:
        """沪深300 日线。"""
        path = self.root / "沪深300_日线.csv"
        return self._parse_daily(path, ("close",))

    # ------------------------------------------------------------ 计算工具
    @staticmethod
    def close_on_or_before(series: list[dict[str, object]],
                           target_date: str) -> Optional[dict[str, object]]:
        """返回 date <= target_date 的最后一条（ISO 日期可按字典序比较）。"""
        hit = None
        for rec in series:
            if rec["date"] <= target_date:
                hit = rec
            else:
                break
        return hit

    @staticmethod
    def window_return(series: list[dict[str, object]],
                      start_date: str, end_date: str) -> Optional[float]:
        """区间前复权收益率：close_end/close_start - 1。"""
        a = LocalDataProvider.close_on_or_before(series, start_date)
        b = LocalDataProvider.close_on_or_before(series, end_date)
        if not a or not b or not a["close"]:
            return None
        return b["close"] / a["close"] - 1.0

    @staticmethod
    def annualized_volatility(series: list[dict[str, object]],
                              start_date: str, end_date: str) -> Optional[float]:
        """窗口内日对数收益率标准差年化（× sqrt(252)）。"""
        closes = [r["close"] for r in series
                  if start_date <= r["date"] <= end_date and r["close"]]
        if len(closes) < 3:
            return None
        import math
        rets = [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes))]
        return statistics.pstdev(rets) * math.sqrt(252)

    # ------------------------------------------------------------ Protocol 接口
    def get_data_slice(self, company,
                       source_ids: frozenset[str]) -> dict[str, object]:
        """按角色权限返回真实数据切片（键为数据源 id）。"""
        code = getattr(company, "code", company)
        slice_map: dict[str, object] = {}
        for sid in source_ids:
            if sid == "cninfo":
                slice_map[sid] = {
                    "financial_years": self.annual_years(company),
                    "announcements": len(self.announcements(company)),
                    "composition": len(self.business_composition(company)),
                }
            elif sid == "baostock":
                slice_map[sid] = {"price_bars": len(self.price_daily(company)),
                                  "valuation_bars": len(self.valuation_daily(company))}
            elif sid == "cls":
                slice_map[sid] = {"news": len(self.news(company))}
            elif sid == "broker_report":
                slice_map[sid] = {"pdfs": len(self.broker_reports(company))}
            elif sid == "sw_industry":
                slice_map[sid] = {"peer_rows": len(self.peer_valuation())}
            elif sid == "akshare":
                slice_map[sid] = {"macro_indicators": 5}
            else:
                # 本地缺失源：显式登记为不可用，不返回空记录伪装。
                slice_map[sid] = {"available": False, "company": code}
        return slice_map
