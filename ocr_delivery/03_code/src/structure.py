"""OCR 结果结构化：阅读顺序、表格行聚类、金额/数字抽取、置信度统计。

说明（诚实边界）
    * 这里的“表格”是基于 OCR 文本框坐标的启发式重建：按纵坐标聚行、横坐标排列，
      不依赖 PDF 表格线；扫描件中跨列合并、无线条表格可能错位。对表格精度要求高的
      场景应引入版面分析模型（见 docs/PLAN.md 备选：PaddleOCR PP-Structure）。
    * 金额抽取为规则层，只做“识别 + 归一化”，不做会计语义判断；原始字符串一并保留。
"""

from __future__ import annotations

import re
import statistics
from typing import Optional

# 金额/数字：可选币种符号 + 数字（千分位/小数） + 可选中文/单位
RE_AMOUNT = re.compile(
    r"(?P<cur>¥|￥|人民币|美元|港币|HK\$|US\$|USD|RMB)?"
    r"\s?(?P<num>-?\d[\d,]*\.?\d*)"
    r"\s?(?P<unit>亿元|万元|亿|万|元|个百分点|%)?"
)
RE_YEAR = re.compile(r"^\d{4}$")
MONEY_UNIT_FACTOR = {"亿": 1e8, "亿元": 1e8, "万": 1e4, "万元": 1e4, "元": 1}


# ---------------------------------------------------------------- 坐标归一化
def bbox_from_box(box: list) -> list[float]:
    """把 OCR 框统一为 [x0, y0, x1, y1]；兼容四点多边形与四点列表。"""
    pts = box
    if isinstance(box, list) and box and isinstance(box[0], (list, tuple)):
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        return [min(xs), min(ys), max(xs), max(ys)]
    x0, y0, x1, y1 = (float(v) for v in box[:4])
    return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]


def _cy(b: dict) -> float:
    return (b["bbox"][1] + b["bbox"][3]) / 2


def _cx(b: dict) -> float:
    return (b["bbox"][0] + b["bbox"][2]) / 2


# ---------------------------------------------------------------- 阅读顺序
def cluster_rows(boxes: list[dict], tol_frac: float = 0.03) -> list[list[dict]]:
    """按纵坐标把同行文本框聚到一起；容差取文本平均高度的 tol_frac。"""
    if not boxes:
        return []
    heights = [b["bbox"][3] - b["bbox"][1] for b in boxes]
    tol = max(10.0, statistics.median(heights) * 0.25)
    ordered = sorted(boxes, key=lambda b: _cy(b))
    rows: list[list[dict]] = []
    for b in ordered:
        placed = False
        for row in rows:
            row_cy = statistics.median([_cy(x) for x in row])
            if abs(_cy(b) - row_cy) <= tol:
                row.append(b)
                placed = True
                break
        if not placed:
            rows.append([b])
    for row in rows:
        row.sort(key=_cx)
    rows.sort(key=lambda r: statistics.median([_cy(x) for x in r]))
    return rows


def to_blocks(boxes: list[dict], page_no: int) -> list[dict]:
    """文本框 -> 带阅读顺序的 block；block_id 形如 p3-b00。"""
    blocks: list[dict] = []
    order = 0
    for row in cluster_rows(boxes):
        for cell in row:
            blocks.append({
                "block_id": f"p{page_no}-b{order:03d}",
                "page_no": page_no,
                "bbox": [round(v, 1) for v in cell["bbox"]],
                "confidence": round(float(cell["confidence"]), 4),
                "text": cell["text"],
                "reading_order": order,
                "block_type": "text",
            })
            order += 1
    return blocks


# ---------------------------------------------------------------- 表格启发式
def extract_tables(blocks: list[dict], page_no: int) -> list[dict]:
    """把连续的“多单元格行”聚成表格；列按行内横坐标顺序近似对齐。"""
    rows = cluster_rows([
        {"bbox": b["bbox"], "text": b["text"], "confidence": b["confidence"],
         "block_id": b["block_id"]}
        for b in blocks
    ])
    table_rows = [r for r in rows if len(r) >= 2]
    if len(table_rows) < 2:
        return []

    tables: list[dict] = []
    cur: list[list[dict]] = []
    for row in table_rows:
        # 与上一行行中心距离过远则断开，避免把不相邻的表误并
        if cur and abs(_cy(row[0]) - _cy(cur[-1][0])) > 60:
            tables.append(cur)
            cur = []
        cur.append(row)
    if cur:
        tables.append(cur)

    out: list[dict] = []
    for t_idx, rows_group in enumerate(tables):
        n_cols = max(len(r) for r in rows_group)
        grid: list[list[Optional[dict]]] = []
        x0 = y0 = 1e18
        x1 = y1 = -1e18
        for r in rows_group:
            cells: list[Optional[dict]] = []
            for c_idx, cell in enumerate(r):
                cells.append({
                    "block_id": cell["block_id"],
                    "col_index": c_idx,
                    "text": cell["text"],
                    "confidence": round(float(cell["confidence"]), 4),
                    "bbox": [round(v, 1) for v in cell["bbox"]],
                })
                x0 = min(x0, cell["bbox"][0]); y0 = min(y0, cell["bbox"][1])
                x1 = max(x1, cell["bbox"][2]); y1 = max(y1, cell["bbox"][3])
            while len(cells) < n_cols:
                cells.append(None)
            grid.append(cells)
        out.append({
            "table_id": f"p{page_no}-t{t_idx:02d}",
            "page_no": page_no,
            "bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
            "n_rows": len(grid),
            "n_cols": n_cols,
            "reconstruction": "ocr_box_heuristic",
            "rows": grid,
        })
    return out


# ---------------------------------------------------------------- 金额/数字
def extract_amounts(blocks: list[dict], page_no: int) -> list[dict]:
    """抽取金额、百分比与关键数字；返回归一化数值 + 原始字符串 + 上下文。"""
    out: list[dict] = []
    idx = 0
    for b in blocks:
        text = b["text"]
        for m in RE_AMOUNT.finditer(text):
            num_raw = m.group("num").replace(",", "")
            try:
                number = float(num_raw)
            except ValueError:
                continue
            unit = m.group("unit")
            cur = m.group("cur")
            # 排除孤立 4 位年份（如“2025年”），无币种/单位时不视为金额
            if RE_YEAR.match(num_raw) and not unit and not cur:
                continue
            if not unit and not cur:
                continue
            s, e = m.span()
            context = text[max(0, s - 10):min(len(text), e + 10)]
            factor = MONEY_UNIT_FACTOR.get(unit or "", 1)
            out.append({
                "amount_id": f"p{page_no}-a{idx:03d}",
                "page_no": page_no,
                "block_id": b["block_id"],
                "raw": m.group(0).strip(),
                "number": number,
                "currency": cur,
                "unit": unit,
                "normalized_amount": round(number * factor, 4) if unit in MONEY_UNIT_FACTOR else None,
                "context": context,
                "bbox": b["bbox"],
                "confidence": b["confidence"],
            })
            idx += 1
    return out


# ---------------------------------------------------------------- 数字 token
RE_NUMBER = re.compile(r"-?\d[\d,]*\.?\d*%?")


def extract_numbers(blocks: list[dict], page_no: int) -> list[dict]:
    """抽取裸数字与百分比（区别于带币种/单位的金额），供财务报表数字复核。

    排除孤立 4 位年份；保留千分位、小数、负号与百分号。
    """
    out: list[dict] = []
    idx = 0
    for b in blocks:
        for m in RE_NUMBER.finditer(b["text"]):
            raw = m.group(0)
            if not raw or raw in ("-", "."):
                continue
            num_raw = raw.rstrip("%").replace(",", "")
            try:
                number = float(num_raw)
            except ValueError:
                continue
            if RE_YEAR.match(num_raw) and "年" in b["text"]:
                continue
            s, e = m.span()
            out.append({
                "number_id": f"p{page_no}-n{idx:03d}",
                "page_no": page_no,
                "block_id": b["block_id"],
                "raw": raw,
                "number": number,
                "kind": "percent" if raw.endswith("%") else "number",
                "context": b["text"][max(0, s - 10):min(len(b["text"]), e + 10)],
                "bbox": b["bbox"],
                "confidence": b["confidence"],
            })
            idx += 1
    return out


# ---------------------------------------------------------------- 统计
def confidence_stats(blocks: list[dict]) -> dict:
    if not blocks:
        return {"mean": None, "min": None, "max": None, "block_count": 0,
                "text_char_count": 0}
    scores = [b["confidence"] for b in blocks]
    return {
        "mean": round(statistics.fmean(scores), 4),
        "min": round(min(scores), 4),
        "max": round(max(scores), 4),
        "block_count": len(blocks),
        "text_char_count": sum(len(b["text"]) for b in blocks),
    }
