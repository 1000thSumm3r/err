"""宏观指标清洗：GDP / CPI / M2 / PMI / 社融（全局产物）。

输出到 processed/macro/。中文“季度/月份”统一为 ISO 日期；分析列在
“数据频率”边界之前。元数据中的“是否截止1030前可见”被保留为
visible_before_cutoff，是防前视偏差的硬标记，后续取数只能用 True 的行。
"""

from __future__ import annotations

from . import meta
from .io_utils import read_csv_rows, to_float, write_csv, normalize_date
from .paths import Paths

INDICATORS = ("GDP", "CPI", "M2", "PMI", "社融")


def run(paths: Paths) -> list[str]:
    mdir = paths.raw_root / "宏观" / "截止20261030可用"
    if not mdir.exists():
        return []
    out_dir = paths.ensure_out("macro")
    written: list[str] = []

    for ind in INDICATORS:
        src = mdir / f"{ind}.csv"
        if not src.exists():
            continue
        raw_rows = read_csv_rows(src)
        if not raw_rows:
            continue
        analytic, meta_cols = meta.split_columns(
            raw_rows[0].keys(), meta.BOUNDARY["macro"])
        period_col = analytic[0]
        value_cols = analytic[1:]

        out = []
        for raw in raw_rows:
            d = normalize_date(raw.get(period_col))
            if d is None:
                continue
            rec = {"date": d}
            for c in value_cols:
                rec[c] = to_float(raw.get(c))
            rec["visible_before_cutoff"] = raw.get("是否截止1030前可见")
            rec["source"] = raw.get("来源")
            rec["collected_at"] = raw.get("采集时间")
            out.append(rec)
        if out:
            p = out_dir / f"{ind}.csv"
            write_csv(p, out, list(out[0].keys()))
            written.append(str(p))
    return written
