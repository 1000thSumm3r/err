"""元数据列识别与剥离。

原始 CSV 普遍在“分析字段”之后追加一长串采集/口径元数据。清洗时：
    1. 按“边界列”把表头切成分析列与元数据列，分析列进入干净产物；
    2. 元数据列默认丢弃，但其中少量关键溯源字段（来源、公告日、URL、
       采集时间、单位、防前视可见性）被提取为统一的 provenance 列，
       保证可追溯且不污染分析 schema。
"""

from __future__ import annotations

from typing import Iterable

# 表类型 -> 元数据边界列（该列及其后均视为元数据）。
BOUNDARY: dict[str, str] = {
    "financial": "数据源",
    "composition": "收入成本利润单位",
    "dividend": "派息单位",
    "share_change": "公司代码",
    "top_holders": "持股数单位",
    "price_adj": "数据来源",
    "price_raw": "来源",
    "valuation": "估值来源",
    "macro": "数据频率",
    "sw_industry": "采集时间",
}

# 需保留的溯源字段：标准列名 -> 原始列名候选（按优先级）。
PROVENANCE_CANDIDATES: dict[str, tuple[str, ...]] = {
    "source": ("数据来源", "来源", "数据源"),
    "announce_date": ("官方公告日期", "公告日期"),
    "source_url": ("官方原文URL", "来源URL", "链接"),
    "collected_at": ("采集时间",),
    "unit": ("数值单位", "单位", "派息单位"),
    "visible_before_cutoff": ("是否截止1030前可见",),
}


def split_columns(header: Iterable[str], boundary: str
                  ) -> tuple[list[str], list[str]]:
    """按边界列切分；返回 (分析列, 元数据列)。

    若边界列不存在，视为整表均为分析列（不丢数据）。
    """
    cols = list(header)
    if boundary not in cols:
        return cols, []
    k = cols.index(boundary)
    return cols[:k], cols[k:]


def extract_provenance(meta_row: dict[str, str]) -> dict[str, str | None]:
    """从元数据行提取关键溯源字段为统一 schema；缺失为 None。"""
    out: dict[str, str | None] = {}
    for std_name, candidates in PROVENANCE_CANDIDATES.items():
        val = next((meta_row[c] for c in candidates if c in meta_row), None)
        out[std_name] = val.strip() if isinstance(val, str) and val.strip() else None
    return out
