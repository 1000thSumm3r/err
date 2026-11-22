"""行情数据清洗：前复权/不复权日线、复权因子、停牌记录。

输出到 processed/price/<公司slug>/，统一 ISO 日期、float 数值，剥离
尾部采集/口径元数据，仅保留来源与采集时间作为溯源列。
"""

from __future__ import annotations

from . import meta
from .io_utils import read_csv_rows, to_float, write_csv, normalize_date
from .paths import CompanyDir, Paths


def _clean_daily(raw_rows: list[dict], boundary: str,
                 col_map: dict[str, str]) -> tuple[list[dict], list[str]]:
    """通用日线清洗：按边界剥离元数据，日期标准化、数值转 float。"""
    if not raw_rows:
        return [], []
    analytic, meta_cols = meta.split_columns(raw_rows[0].keys(), boundary)
    prov = meta.extract_provenance({c: raw_rows[0].get(c) for c in meta_cols})
    out: list[dict] = []
    for raw in raw_rows:
        d = normalize_date(raw.get("date"))
        if d is None:
            continue
        rec = {"date": d}
        for raw_col in analytic:
            if raw_col == "date":
                continue
            std = col_map.get(raw_col, raw_col)
            rec[std] = to_float(raw.get(raw_col))
        rec["source"] = prov.get("source")
        rec["collected_at"] = prov.get("collected_at")
        out.append(rec)
    fieldnames = list(out[0].keys()) if out else []
    return out, fieldnames


def run(paths: Paths, company: CompanyDir) -> list[str]:
    cdir = company.path
    out_dir = paths.ensure_out("price", company)
    written: list[str] = []

    # ---- 前复权日线（文件名带采集日，用 glob 发现）----
    adj_files = sorted(cdir.glob("行情/日线_前复权_*.csv"))
    if adj_files:
        rows, fields = _clean_daily(
            read_csv_rows(adj_files[0]), meta.BOUNDARY["price_adj"], {})
        if rows:
            p = out_dir / "daily_qfq.csv"
            write_csv(p, rows, fields)
            written.append(str(p))

    # ---- 不复权日线（含换手率/涨跌幅/估值等 BaoStock 列）----
    raw_path = cdir / "行情" / "日线_不复权.csv"
    if raw_path.exists():
        col_map = {"pctChg": "pct_chg", "isST": "is_st", "code": "code"}
        rows, fields = _clean_daily(
            read_csv_rows(raw_path), meta.BOUNDARY["price_raw"], col_map)
        if rows:
            p = out_dir / "daily_raw.csv"
            write_csv(p, rows, fields)
            written.append(str(p))

    # ---- 复权因子事件表（纯分析，无元数据边界）----
    fac_path = cdir / "行情" / "复权因子_事件表.csv"
    if fac_path.exists():
        fac_rows = []
        for raw in read_csv_rows(fac_path):
            d = normalize_date(raw.get("dividOperateDate"))
            if d is None:
                continue
            fac_rows.append({
                "date": d,
                "code": raw.get("code"),
                "fore_factor": to_float(raw.get("foreAdjustFactor")),
                "back_factor": to_float(raw.get("backAdjustFactor")),
                "adjust_factor": to_float(raw.get("adjustFactor")),
            })
        if fac_rows:
            p = out_dir / "adjust_factor.csv"
            write_csv(p, fac_rows, list(fac_rows[0].keys()))
            written.append(str(p))

    # ---- 停牌记录（纯分析）----
    susp_path = cdir / "行情" / "停牌记录.csv"
    if susp_path.exists():
        susp_rows = []
        for raw in read_csv_rows(susp_path):
            d = normalize_date(raw.get("date"))
            if d is None:
                continue
            susp_rows.append({
                "date": d,
                "code": raw.get("code"),
                "tradestatus": to_float(raw.get("tradestatus")),
                "pct_chg": to_float(raw.get("pctChg")),
                "is_st": to_float(raw.get("isST")),
            })
        if susp_rows:
            p = out_dir / "suspension.csv"
            write_csv(p, susp_rows, list(susp_rows[0].keys()))
            written.append(str(p))

    return written
