"""通用 I/O 与字段规范化：CSV/JSONL 读写、多格式日期、数值与比例统一。

仅使用标准库（csv / json / pathlib / datetime / re），与项目“无 pandas”
的工程约束一致。所有“转换”都不改变原始语义，缺失统一为 None。
"""

from __future__ import annotations

import csv
import json
import re
from datetime import date
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------- 数值
def to_float(value: object) -> Optional[float]:
    """空串/None -> None；可转则 float，否则 None（不抛异常）。"""
    if value is None:
        return None
    s = str(value).strip().replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def percent_to_ratio(value: object) -> Optional[float]:
    """百分数（如 54.5、4.6）-> 小数（0.545、0.046）。"""
    v = to_float(value)
    return None if v is None else v / 100.0


# ---------------------------------------------------------------- 文本
def clean_text(s: object) -> Optional[str]:
    """折叠连续空白、去首尾空格；空值 -> None。"""
    if s is None:
        return None
    out = re.sub(r"\s+", " ", str(s)).strip()
    return out or None


# ---------------------------------------------------------------- 日期
_QUARTER_END = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}


def _from_digits(s: str) -> Optional[str]:
    """8 位 YYYYMMDD 或 6 位 YYYYMM（月末取该月 1 号占位，由调用方细化）。"""
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    if len(s) == 6 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-01"
    return None


def _from_chinese(s: str) -> Optional[str]:
    """中文期间：“2026年09月份”“2026年10月份”“2026年第1-3季度”。"""
    m = re.match(r"(\d{4})年\s*(\d{1,2})\s*月份", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        return f"{y:04d}-{mo:02d}-{_month_end_day(y, mo):02d}"
    q = re.match(r"(\d{4})年\s*第?\s*(\d)(?:\s*[-–~]\s*(\d))?\s*季度", s)
    if q:
        y = int(q.group(1))
        qn = int(q.group(3) or q.group(2))   # “1-3季度”取第 3 季度期末
        mmdd = _QUARTER_END[qn]
        return f"{y:04d}-{mmdd}"
    return None


def _month_end_day(y: int, m: int) -> int:
    if m == 12:
        return 31
    return (date(y, m + 1, 1) - date(y, m, 1)).days


def normalize_date(raw: object) -> Optional[str]:
    """把项目内出现的各类日期统一为 ISO“YYYY-MM-DD”；无法解析返回 None。

    支持：ISO、ISO+T、斜杠（含不补零/带时分）、8 位 YYYYMMDD、
    6 位 YYYYMM、中文“YYYY年MM月份/第X季度”。
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None

    head = s.split()[0]                       # 去掉“16:46”等时间部分
    head = head.split("T", 1)[0]

    if re.fullmatch(r"\d+", head):
        return _from_digits(head)
    if "年" in head:
        return _from_chinese(head)

    head = head.replace("/", "-")
    parts = head.split("-")
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        y, mo, d = (int(p) for p in parts)
        return f"{y:04d}-{mo:02d}-{d:02d}"
    return None


def year_month(iso_date: str) -> str:
    """ISO 日期 -> “YYYY-MM”，用于月度/季度聚合。"""
    return iso_date[:7]


# ---------------------------------------------------------------- 文件读写
def read_csv_rows(path: str | Path) -> list[dict[str, str]]:
    """读取 utf-8-sig CSV 为字典行列表。"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: str | Path, rows: list[dict], fieldnames: list[str]) -> None:
    """写 utf-8-sig CSV（Excel 可直接打开）；None 写为空。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def write_jsonl(path: str | Path, rows: list[dict]) -> None:
    """写 JSONL（UTF-8、无 BOM），适合嵌套结构。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
