"""申万行业与可比公司清洗（全局产物）。

输出到 processed/industry/。行业估值表按“采集时间”边界剥离元数据，
其余表为纯分析结构。日期列标准化、数值列转 float，列名保持可追溯。
"""

from __future__ import annotations

from . import meta
from .io_utils import read_csv_rows, to_float, write_csv, normalize_date
from .paths import Paths

# 文件名 -> (日期列, 数值列, 是否带“采集时间”边界)
SPECS: dict[str, tuple[tuple[str, ...], tuple[str, ...], bool]] = {
    "一级行业估值.csv": (
        (), ("成份个数", "静态市盈率", "TTM(滚动)市盈率",
             "市净率", "静态股息率"), True),
    "二级行业估值.csv": (
        (), ("成份个数", "静态市盈率", "TTM(滚动)市盈率",
             "市净率", "静态股息率"), True),
    "可比公司估值_20261030.csv": (
        ("日期",), ("收盘价", "PE_TTM", "PB_MRQ", "PS_TTM"), False),
    "可比公司_各行业前10.csv": (
        (), ("最新权重",), False),
    "五家公司所属行业成分股.csv": (
        (), ("最新权重",), False),
    "五家公司行业归属.csv": (
        ("上市时间",), ("总股本(亿股)", "流通股(亿股)",
                        "总市值(亿元)", "流通市值(亿元)"), False),
}


def run(paths: Paths) -> list[str]:
    sdir = paths.raw_root / "申万行业"
    if not sdir.exists():
        return []
    out_dir = paths.ensure_out("industry")
    written: list[str] = []

    for fname, (date_cols, num_cols, has_boundary) in SPECS.items():
        src = sdir / fname
        if not src.exists():
            continue
        raw_rows = read_csv_rows(src)
        if not raw_rows:
            continue
        cols = list(raw_rows[0].keys())
        if has_boundary:
            cols, _ = meta.split_columns(
                cols, meta.BOUNDARY["sw_industry"])

        out = []
        for raw in raw_rows:
            rec = {}
            for c in cols:
                if c in date_cols:
                    rec[c] = normalize_date(raw.get(c))
                elif c in num_cols:
                    rec[c] = to_float(raw.get(c))
                else:
                    rec[c] = raw.get(c)
            out.append(rec)
        if out:
            p = out_dir / fname
            write_csv(p, out, cols)
            written.append(str(p))
    return written
