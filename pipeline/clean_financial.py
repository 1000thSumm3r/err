"""财务三表清洗：宽表 -> 长表，并聚合全部报告期。

原始每个文件是“表头 + 1 行”的宽表（科目 -> 值）。本模块：
    * 遍历 财务报表/ 下所有报告期（一/半/三/年报）与三表；
    * 剥离“数据源”起的元数据，但保留公告日期（防前视的关键）、
      是否审计、官方原文 URL 作为溯源列；
    * 同时产出：按三表分开的宽表（每报告期一行）与统一长表
      （company, report_date, period, statement, item, value）。
"""

from __future__ import annotations

import re
from collections import OrderedDict

from . import meta
from .io_utils import read_csv_rows, to_float, write_csv, normalize_date
from .paths import CompanyDir, Paths

FILE_RE = re.compile(
    r"(\d{4})(年报|一季报|半年报|三季报)_"
    r"(利润表|资产负债表|现金流量表)\.csv"
)
PERIOD_ORDER = {"一季报": 1, "半年报": 2, "三季报": 3, "年报": 4}
STATEMENT_FILE = {"利润表": "income_statement.csv",
                  "资产负债表": "balance_sheet.csv",
                  "现金流量表": "cashflow.csv"}


def _parse_file(path):
    m = FILE_RE.match(path.name)
    if not m:
        return None
    return int(m.group(1)), m.group(2), m.group(3)


def run(paths: Paths, company: CompanyDir) -> list[str]:
    fdir = company.path / "财务报表"
    if not fdir.exists():
        return []

    # statement -> 报告期宽表记录；并维护该表科目列的并集（有序）。
    by_stmt: dict[str, list[dict]] = {"利润表": [], "资产负债表": [],
                                      "现金流量表": []}
    item_cols: dict[str, "OrderedDict[str, None]"] = {
        k: OrderedDict() for k in by_stmt}

    parsed = [(p, _parse_file(p)) for p in fdir.glob("*.csv")]
    parsed = [(p, t) for p, t in parsed if t]
    parsed.sort(key=lambda x: (x[1][0], PERIOD_ORDER[x[1][1]]))

    for path, (_, period_label, statement) in parsed:
        raw_rows = read_csv_rows(path)
        if not raw_rows:
            continue
        raw = raw_rows[0]
        analytic, meta_cols = meta.split_columns(
            raw.keys(), meta.BOUNDARY["financial"])
        prov = meta.extract_provenance({c: raw.get(c) for c in meta_cols})

        report_date = normalize_date(raw.get("报告日"))
        if report_date is None:
            continue
        base = {
            "company_code": company.code,
            "report_date": report_date,
            "period_label": period_label,
            "announce_date": normalize_date(prov.get("announce_date")),
            "audited": raw.get("是否审计"),
            "source_url": prov.get("source_url"),
        }
        for col in analytic:
            if col == "报告日":
                continue
            base[col] = to_float(raw.get(col))
            item_cols[statement][col] = None
        by_stmt[statement].append(base)

    out_dir = paths.ensure_out("financial", company)
    written: list[str] = []
    lead = ["company_code", "report_date", "period_label",
            "announce_date", "audited", "source_url"]

    long_rows: list[dict] = []
    for statement, rows in by_stmt.items():
        if not rows:
            continue
        cols = lead + [c for c in item_cols[statement].keys()]
        p = out_dir / STATEMENT_FILE[statement]
        write_csv(p, rows, cols)
        written.append(str(p))
        for r in rows:
            for item in item_cols[statement].keys():
                long_rows.append({
                    "company_code": company.code,
                    "report_date": r["report_date"],
                    "period_label": r["period_label"],
                    "announce_date": r["announce_date"],
                    "statement": statement,
                    "item": item,
                    "value": r.get(item),
                })

    if long_rows:
        p = out_dir / "financial_long.csv"
        write_csv(p, long_rows, list(long_rows[0].keys()))
        written.append(str(p))
    return written
