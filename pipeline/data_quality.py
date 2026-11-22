"""数据质量与完整性校验：字段画像、资产盘点、缺失源登记、确定性异常检测。

本模块只做"可由代码确定性判定"的检查，不做主观打分：
    * 字段画像：每列空值率、数值可解析率、负值数；日期列解析失败与越界。
    * 资产盘点：CSV / PDF / TXT 的数量、规模、时间覆盖。
    * 业务异常：财务关键科目（营收 / 总资产 / 净利润）为负或缺失。
    * 缺失源：物理上不存在、需外部补数的数据域，逐项登记影响与补数方式。

输出（processed/quality/）
    field_profile.jsonl     每文件每列的统计
    file_coverage.csv       每文件行数、字段数、首末日期、越界数
    asset_inventory.jsonl   CSV/PDF/TXT 资产盘点
    missing_sources.jsonl   物理缺失源登记
    anomalies.jsonl         确定性业务异常
    data_quality_report.md  可读汇总
"""

from __future__ import annotations

from pathlib import Path

from .io_utils import (normalize_date, read_csv_rows, to_float, write_csv,
                       write_jsonl)
from .paths import Paths
from .windows import ANALYSIS_END

# 日期列识别关键词（仅对这些列做日期解析，避免把 ID/代码误判为日期）。
DATE_COL_KW = ("日期", "时间", "date", "Date")

# 财务关键科目（列名包含即检查），用于负值 / 缺失异常。
KEY_FINANCIAL_FIELDS = ("营业收入", "营业总收入", "资产总计",
                        "负债合计", "净利润", "归属于母公司")


# ============================================================ 物理缺失源登记
MISSING_SOURCES: list[dict] = [
    {"source_id": "second_market_data", "name": "行情/财务第二数据源(tushare等)",
     "category": "数据交叉验证", "status": "物理缺失",
     "impact": "当前行情与财务为单源，无法交叉验证，存在单点错误风险",
     "acquisition": "接入 tushare pro / akshare 同口径数据，按交易日与科目对账",
     "priority": "high"},
    {"source_id": "cnipa_patent", "name": "国家知识产权局专利数据",
     "category": "研发创新", "status": "物理缺失",
     "impact": "无法量化专利数量/质量，研发实力与技术壁垒缺少客观指标",
     "acquisition": "cnipa 开放接口或 incoPat，按申请人检索并按年统计",
     "priority": "medium"},
    {"source_id": "qcc_business", "name": "企查查工商信息",
     "category": "股权与关联方", "status": "物理缺失",
     "impact": "股权穿透、对外投资、关联交易、实际控制人链条无法核验",
     "acquisition": "企查查/天眼查 API，拉取工商、股东、对外投资、分支机构",
     "priority": "medium"},
    {"source_id": "supply_chain", "name": "产业链图谱(供应商/客户)",
     "category": "上下游关系", "status": "物理缺失",
     "impact": "前五大供应商/客户之外的产业链关系、同业竞争无法分析",
     "acquisition": "结合年报附注与第三方产业链库构建关系图",
     "priority": "medium"},
    {"source_id": "consensus_estimate", "name": "分析师一致预期(Wind/朝阳永续)",
     "category": "市场预期", "status": "物理缺失",
     "impact": "缺少盈利预测、目标价与评级分布，无法做预期差与估值锚定分析",
     "acquisition": "Wind/朝阳永续一致预期接口，按个股取 N 年预测与评级",
     "priority": "high"},
    {"source_id": "industry_high_frequency", "name": "行业高频景气数据",
     "category": "行业景气", "status": "物理缺失",
     "impact": "缺销量/价格/产能利用率/库存等高频指标，景气拐点判断滞后",
     "acquisition": "行业协会、SMM、乘联会等，按月入库并标注发布日",
     "priority": "medium"},
    {"source_id": "alternative_data", "name": "另类数据(招聘/舆情/客流)",
     "category": "前瞻信号", "status": "物理缺失",
     "impact": "缺少经营前瞻信号，难以在财报披露前捕捉边际变化",
     "acquisition": "招聘平台、舆情、门店客流等 API，按时间窗聚合",
     "priority": "low"},
]


# ============================================================ 单文件字段画像
def _profile_csv(path: Path, rel: str) -> tuple[list[dict], dict]:
    rows = read_csv_rows(path)
    n = len(rows)
    header = list(rows[0].keys()) if rows else []

    coverage = {"file": rel, "rows": n, "columns": len(header),
                "first_date": None, "last_date": None,
                "date_parse_fail": 0, "future_dates": 0}
    field_rows: list[dict] = []

    for col in header:
        nonempty = [r.get(col) for r in rows
                    if r.get(col) is not None and str(r.get(col)).strip() != ""]
        null_count = n - len(nonempty)
        rec = {"file": rel, "field": col, "rows": n,
               "non_null": len(nonempty), "null_count": null_count,
               "null_rate": round(null_count / n, 4) if n else None}

        is_date_col = any(k in col for k in DATE_COL_KW)
        iso_dates: list[str] = []
        numeric_ok = 0
        negative = 0
        for v in nonempty:
            if is_date_col:
                d = normalize_date(v)
                if d:
                    iso_dates.append(d)
                else:
                    rec.setdefault("date_parse_fail", 0)
                    rec["date_parse_fail"] += 1
            x = to_float(v)
            if x is not None:
                numeric_ok += 1
                if x < 0:
                    negative += 1

        rec["numeric_parseable"] = numeric_ok
        rec["negative_count"] = negative
        field_rows.append(rec)

        if is_date_col and iso_dates:
            coverage["first_date"] = min(iso_dates)
            coverage["last_date"] = max(iso_dates)
            coverage["date_parse_fail"] += rec.get("date_parse_fail", 0)
            coverage["future_dates"] = sum(1 for d in iso_dates
                                           if d > ANALYSIS_END)
    return field_rows, coverage


# ============================================================ 业务异常检测
def _financial_anomalies(path: Path, rel: str) -> list[dict]:
    """财务关键科目为负或整列缺失时登记异常。"""
    rows = read_csv_rows(path)
    if not rows:
        return []
    out: list[dict] = []
    for col in rows[0].keys():
        if not any(k in col for k in KEY_FINANCIAL_FIELDS):
            continue
        vals = [to_float(r.get(col)) for r in rows]
        present = [v for v in vals if v is not None]
        if not present:
            out.append({"file": rel, "field": col, "type": "关键科目全缺失",
                        "detail": "该列无任何可解析数值"})
            continue
        bad = [v for v in present if v < 0]
        if bad:
            out.append({"file": rel, "field": col, "type": "关键科目出现负值",
                        "detail": f"负值 {len(bad)} 处，最小 {min(bad)}"})
    return out


# ============================================================ 资产盘点
def _inventory(paths: Paths) -> list[dict]:
    inv: list[dict] = []
    for ext, kind in ((".csv", "csv"), (".txt", "txt"), (".pdf", "pdf")):
        for f in paths.raw_root.rglob(f"*{ext}"):
            if not f.is_file():
                continue
            inv.append({
                "type": kind,
                "rel": f.relative_to(paths.raw_root).as_posix(),
                "size_kb": round(f.stat().st_size / 1024, 1),
            })
    return inv


# ============================================================ 汇总报告
def _build_markdown(coverages: list[dict], anomalies: list[dict],
                    inventory: list[dict]) -> str:
    n_csv = sum(1 for x in inventory if x["type"] == "csv")
    n_pdf = sum(1 for x in inventory if x["type"] == "pdf")
    n_txt = sum(1 for x in inventory if x["type"] == "txt")
    mb = round(sum(x["size_kb"] for x in inventory) / 1024, 1)
    lines = [
        "# 数据质量与完整性报告",
        f"- 分析截止日（防前视基准）：{ANALYSIS_END}",
        f"- 资产规模：CSV {n_csv} 个、PDF {n_pdf} 个、TXT {n_txt} 个，合计 {mb} MB",
        f"- 业务异常：{len(anomalies)} 项；物理缺失源：{len(MISSING_SOURCES)} 项",
        "",
        "## 各文件覆盖范围",
        "| 文件 | 行数 | 字段数 | 首日期 | 末日期 | 日期解析失败 | 越界日期 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for c in coverages:
        lines.append("| {file} | {rows} | {columns} | {a} | {b} | {c} | {d} |".format(
            file=c["file"], rows=c["rows"], columns=c["columns"],
            a=c["first_date"] or "-", b=c["last_date"] or "-",
            c=c["date_parse_fail"], d=c["future_dates"]))
    lines.extend(["", "## 业务异常"])
    lines += [f"- [{a['type']}] {a['file']} :: {a['field']} — {a['detail']}"
              for a in anomalies] or ["- 无"]
    lines.extend(["", "## 物理缺失源（需外部补数）"])
    for s in MISSING_SOURCES:
        lines.append(f"- [{s['priority']}] {s['name']}：{s['impact']}；补数：{s['acquisition']}")
    return "\n".join(lines) + "\n"


# ============================================================ 编排入口
def run(paths: Paths) -> list[str]:
    out_dir = paths.ensure_out("quality")
    field_rows: list[dict] = []
    coverages: list[dict] = []
    anomalies: list[dict] = []

    for f in sorted(paths.raw_root.rglob("*.csv")):
        rel = f.relative_to(paths.raw_root).as_posix()
        fr, cov = _profile_csv(f, rel)
        field_rows.extend(fr)
        coverages.append(cov)
        if "财务报表" in rel:  # 仅对财务三表做关键科目异常检测
            anomalies.extend(_financial_anomalies(f, rel))

    inventory = _inventory(paths)
    written: list[str] = []

    outputs = {
        "field_profile.jsonl": (write_jsonl, field_rows),
        "missing_sources.jsonl": (write_jsonl, MISSING_SOURCES),
        "anomalies.jsonl": (write_jsonl, anomalies),
        "asset_inventory.jsonl": (write_jsonl, inventory),
    }
    for name, (fn, data) in outputs.items():
        if data:
            p = out_dir / name
            fn(p, data)
            written.append(str(p))

    if coverages:
        p = out_dir / "file_coverage.csv"
        cols = ["file", "rows", "columns", "first_date", "last_date",
                "date_parse_fail", "future_dates"]
        write_csv(p, coverages, cols)
        written.append(str(p))

    md = out_dir / "data_quality_report.md"
    md.write_text(_build_markdown(coverages, anomalies, inventory), encoding="utf-8")
    written.append(str(md))
    return written
