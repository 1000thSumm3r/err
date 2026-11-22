"""基本面清洗：主营构成、分红、股本变更、十大股东。

输出到 processed/corporate/<公司slug>/。各表日期统一 ISO；比例口径统一：
主营构成的比例本就是小数，十大股东的“占总股本持股比例”原始为百分数，
这里转换为小数 holding_ratio，原始语义不丢。
"""

from __future__ import annotations

from . import meta
from .io_utils import (read_csv_rows, to_float, write_csv,
                       normalize_date, percent_to_ratio)
from .paths import CompanyDir, Paths


def _composition(raw_rows: list[dict]) -> list[dict]:
    analytic, _ = meta.split_columns(
        raw_rows[0].keys(), meta.BOUNDARY["composition"])
    out = []
    for raw in raw_rows:
        d = normalize_date(raw.get("报告日期"))
        if d is None:
            continue
        out.append({
            "report_date": d,
            "category_type": raw.get("分类类型"),
            "segment": raw.get("主营构成"),
            "revenue": to_float(raw.get("主营收入")),
            "revenue_share": to_float(raw.get("收入比例")),
            "cost": to_float(raw.get("主营成本")),
            "cost_share": to_float(raw.get("成本比例")),
            "profit": to_float(raw.get("主营利润")),
            "profit_share": to_float(raw.get("利润比例")),
            "gross_margin": to_float(raw.get("毛利率")),
            "announce_date": normalize_date(raw.get("官方公告日期")),
        })
    return out


def _dividend(raw_rows: list[dict]) -> list[dict]:
    out = []
    for raw in raw_rows:
        d = normalize_date(raw.get("公告日期"))
        if d is None:
            continue
        out.append({
            "announce_date": d,
            "bonus_share": to_float(raw.get("送股")),
            "convert": to_float(raw.get("转增")),
            "cash_div_per_10": to_float(raw.get("派息")),
            "status": raw.get("进度"),
            "ex_date": normalize_date(raw.get("除权除息日")),
            "record_date": normalize_date(raw.get("股权登记日")),
            "listing_date": normalize_date(raw.get("红股上市日")),
        })
    return out


def _share_change(raw_rows: list[dict]) -> list[dict]:
    out = []
    for raw in raw_rows:
        d = normalize_date(raw.get("变更日期"))
        if d is None:
            continue
        out.append({
            "change_date": d,
            "total_shares": to_float(raw.get("总股本")),
            "restricted_shares": to_float(raw.get("流通受限股份")),
            "float_shares": to_float(raw.get("已流通股份")),
            "listed_a_shares": to_float(raw.get("已上市流通A股")),
            "reason": raw.get("变动原因"),
        })
    return out


def _top_holders(raw_rows: list[dict]) -> list[dict]:
    out = []
    for raw in raw_rows:
        period = normalize_date(raw.get("报告期"))
        if period is None:
            continue
        out.append({
            "rank": to_float(raw.get("名次")),
            "holder_name": raw.get("股东名称"),
            "share_type": raw.get("股份类型"),
            "shares": to_float(raw.get("持股数")),
            "holding_ratio": percent_to_ratio(raw.get("占总股本持股比例")),
            "change": raw.get("增减"),
            "change_ratio": to_float(raw.get("变动比率")),
            "report_period": period,
            "announce_date": normalize_date(raw.get("官方公告日期")),
        })
    return out


def run(paths: Paths, company: CompanyDir) -> list[str]:
    base = company.path / "基本面"
    if not base.exists():
        return []
    out_dir = paths.ensure_out("corporate", company)
    jobs = {
        "主营构成.csv": ("composition.csv", _composition),
        "分红.csv": ("dividend.csv", _dividend),
        "股本变更.csv": ("share_change.csv", _share_change),
        "十大股东.csv": ("top_holders.csv", _top_holders),
    }
    written: list[str] = []
    for fname, (out_name, func) in jobs.items():
        src = base / fname
        if not src.exists():
            continue
        rows = func(read_csv_rows(src))
        if rows:
            p = out_dir / out_name
            write_csv(p, rows, list(rows[0].keys()))
            written.append(str(p))
    return written
