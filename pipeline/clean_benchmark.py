"""沪深300 大盘基准清洗（全局产物）。

原始日期为斜杠且不补零（如 2005/1/4），统一为 ISO；OHLCV 转 float。
输出到 processed/benchmark/，用于相对大盘的超额收益、beta 等基准计算。
"""

from __future__ import annotations

from .io_utils import read_csv_rows, to_float, write_csv, normalize_date
from .paths import Paths

NUM_COLS = ("open", "high", "low", "close", "volume", "amount")


def run(paths: Paths) -> list[str]:
    src = paths.raw_root / "沪深300_日线.csv"
    if not src.exists():
        return []
    out = []
    for raw in read_csv_rows(src):
        d = normalize_date(raw.get("date"))
        if d is None:
            continue
        rec = {"date": d}
        for c in NUM_COLS:
            rec[c] = to_float(raw.get(c))
        out.append(rec)
    if not out:
        return []
    p = paths.ensure_out("benchmark") / "csi300_daily.csv"
    write_csv(p, out, list(out[0].keys()))
    return [str(p)]
