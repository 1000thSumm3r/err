"""估值日频清洗：PE/PB/PS、市值、股息率。

输出到 processed/valuation/<公司slug>/。边界列为“估值来源”，其后的
市值/股息率口径与采集时间作为元数据剥离，仅保留来源与采集时间溯源。
"""

from __future__ import annotations

from . import meta
from .io_utils import read_csv_rows, to_float, write_csv, normalize_date
from .paths import CompanyDir, Paths


def run(paths: Paths, company: CompanyDir) -> list[str]:
    src = company.path / "估值_交易日日频.csv"
    if not src.exists():
        return []

    raw_rows = read_csv_rows(src)
    if not raw_rows:
        return []
    analytic, meta_cols = meta.split_columns(
        raw_rows[0].keys(), meta.BOUNDARY["valuation"])
    prov = meta.extract_provenance(
        {c: raw_rows[0].get(c) for c in meta_cols})

    out: list[dict] = []
    for raw in raw_rows:
        d = normalize_date(raw.get("date"))
        if d is None:
            continue
        rec = {"date": d}
        for col in analytic:
            if col != "date":
                rec[col] = to_float(raw.get(col))
        rec["source"] = prov.get("source")
        rec["collected_at"] = prov.get("collected_at")
        out.append(rec)

    if not out:
        return []
    p = paths.ensure_out("valuation", company) / "valuation_daily.csv"
    write_csv(p, out, list(out[0].keys()))
    return [str(p)]
