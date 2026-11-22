"""PDF 解析基础设施：基于 PyMuPDF 的文本/表格提取、章节识别、分块。

设计约束
    * 仅本模块（PDF 层）依赖 pymupdf；其余清洗仍只用标准库。
    * 本模块只提供"打开 -> 提取 -> 定位章节 -> 分块"的原子能力，
      不做业务决策；三类 PDF 的差异化编排由 clean_pdf 负责。
    * 解析不改变原始语义：只做行内空白规范化，缺失统一为 None。
"""

from __future__ import annotations

import re
from typing import Optional

from .io_utils import clean_text

# pymupdf 为可选依赖：缺失时延迟报错，保证纯标准库步骤仍可 import / dry-run。
try:
    import pymupdf
except ImportError:  # 兼容旧版本 PyMuPDF 的 import fitz
    try:
        import fitz as pymupdf  # type: ignore
    except ImportError:
        pymupdf = None  # type: ignore


def require_pymupdf():
    """显式校验依赖，给出可操作的安装提示。"""
    if pymupdf is None:
        raise RuntimeError("未安装 PyMuPDF，无法解析 PDF；请先 `pip install pymupdf`")
    return pymupdf


# ============================================================ 标题识别
# 财报正文的"第X节"（一级章节）
RE_SECTION = re.compile(r"^第[一二三四五六七八九十百]+节[\s、.．]*(.+?)\s*$")
# 公告/研报内部的"一、二、"（二级标题）
RE_CN_NUM = re.compile(r"^[一二三四五六七八九十]+、\s*(.+)$")
# "（一）（二）"等三级编号，仅用于识别，不单独切章
RE_PAREN = re.compile(r"^（[一二三四五六七八九十]+）")
# 目录引导符：连续点号（半角 . 或全角 ．），用于排除目录条目，正文章节标题不含
RE_TOC_DOTS = re.compile(r"[.．]{2,}")

# 分块默认参数：中文约 1 字符 ≈ 0.6~0.7 token，1200 字 ≈ 800 token。
DEFAULT_CHUNK_CHARS = 1200
DEFAULT_OVERLAP_CHARS = 150


# ============================================================ 打开与提取
def open_pdf(path: str):
    """打开 PDF，返回 pymupdf 文档对象（调用方负责 close）。"""
    m = require_pymupdf()
    return m.open(path)


def normalize_lines(raw: str) -> str:
    """保留换行的文本规范化：统一换行、折叠行内空白、删除空行。

    与 io_utils.clean_text 的区别：后者会把换行也折叠掉，不适合整页文档。
    """
    out: list[str] = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        s = re.sub(r"[ \t　]+", " ", line).strip()
        if s:
            out.append(s)
    return "\n".join(out)


def extract_tables(page) -> list[list[list[Optional[str]]]]:
    """抽取一页内全部表格，返回 [表格][行][列] 的文本单元格（None 表示空）。"""
    out: list[list[list[Optional[str]]]] = []
    for tab in page.find_tables().tables:
        rows: list[list[Optional[str]]] = []
        for row in tab.extract():
            rows.append([clean_text(c) if c is not None else None for c in row])
        out.append(rows)
    return out


def table_to_text(rows: list[list[Optional[str]]]) -> str:
    """把表格转成 Markdown 风格文本，随正文一起进入检索（首行视为表头）。"""
    lines: list[str] = []
    for i, row in enumerate(rows):
        lines.append(" | ".join("" if c is None else c for c in row))
        if i == 0:  # 表头分隔线
            lines.append(" | ".join(["---"] * len(row)))
    return "\n".join(lines)


def extract_pages(doc) -> list[dict]:
    """逐页提取规范化文本，返回 [{page_no, text}]，页码从 1 开始。"""
    pages: list[dict] = []
    for i in range(doc.page_count):
        pages.append({
            "page_no": i + 1,
            "text": normalize_lines(doc[i].get_text("text")),
        })
    return pages


# ============================================================ 章节识别与切分
def _flat_lines(pages: list[dict]) -> list[tuple[int, str]]:
    """把多页文本展开为 (页码, 行) 的扁平序列，保证章节边界精确到行。"""
    flat: list[tuple[int, str]] = []
    for p in pages:
        for line in p["text"].split("\n"):
            flat.append((p["page_no"], line))
    return flat


def _is_heading(line: str, level: int) -> bool:
    # 先排除目录条目（带连续点引导符），避免把目录里的章节列表误判为标题
    if RE_TOC_DOTS.search(line):
        return False
    if level == 1:
        return bool(RE_SECTION.match(line))
    # 二级标题加长度约束，避免把以"一、"开头的正文误判为标题
    return bool(RE_CN_NUM.match(line)) and len(line) <= 40


def split_sections(pages: list[dict], level: int = 1) -> list[dict]:
    """按标题把全文切分为章节，返回 [{section, level, start_page, text}]。

    财报用 level=1（第X节）；公告/研报无"第X节"时可用 level=2（一、）。
    若全文未识别到任何标题，整体作为一个"全文"章节返回，不丢内容。
    """
    flat = _flat_lines(pages)
    sections: list[dict] = []
    cur: Optional[dict] = None

    for pg, line in flat:
        if _is_heading(line, level):
            if cur is not None:
                sections.append(cur)
            cur = {"section": line, "level": level,
                   "start_page": pg, "lines": [line]}
        else:
            if cur is None:  # 首个标题之前的封面/目录内容
                cur = {"section": "文首(封面/目录)", "level": level,
                       "start_page": pg, "lines": []}
            cur["lines"].append(line)

    if cur is not None:
        sections.append(cur)

    for s in sections:
        s["text"] = "\n".join(s.pop("lines"))
    return sections


# ============================================================ 分块
def chunk_text(text: str, size: int = DEFAULT_CHUNK_CHARS,
               overlap: int = DEFAULT_OVERLAP_CHARS) -> list[str]:
    """按字符窗口切分长文本，带 overlap，优先在换行/句读边界断开。

    短于一个窗口的文本直接返回单块；空文本返回空列表。
    """
    text = text.strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]

    chunks: list[str] = []
    n = len(text)
    start = 0
    while start < n:
        end = min(start + size, n)
        if end < n:  # 在窗口后半段寻找最近的自然边界，避免切断句子
            window = text[start:end]
            br = max(window.rfind("\n"), window.rfind("。"),
                     window.rfind("；"), window.rfind(".”"))
            if br > size * 0.5:
                end = start + br + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


# ============================================================ 文件名/期间解析
# 财报文件名：2025年报_1225002214、2026三季报_xxx、2022半年报_xxx
RE_FIN_NAME = re.compile(r"^(\d{4})(年报|半年报|中报|一季报|三季报|季报)_?\d*$")

# 期间类型 -> (标准 kind, 期末 MM-DD)
PERIOD_KIND: dict[str, tuple[str, Optional[str]]] = {
    "年报": ("annual", "12-31"),
    "半年报": ("semi", "06-30"),
    "中报": ("semi", "06-30"),
    "一季报": ("q1", "03-31"),
    "三季报": ("q3", "09-30"),
    "季报": ("quarter", None),
}


def parse_fin_filename(stem: str) -> Optional[dict]:
    """解析财报文件名，返回 {year, period_kind, kind_label, period_end}。"""
    m = RE_FIN_NAME.match(stem)
    if not m:
        return None
    y, label = m.group(1), m.group(2)
    kind, mmdd = PERIOD_KIND[label]
    return {
        "year": int(y),
        "period_kind": kind,
        "kind_label": label,
        "period_end": f"{y}-{mmdd}" if mmdd else None,
    }


# 研报文件名末尾的发布日期：研报_爱建证券_..._20261008
RE_REPORT_DATE = re.compile(r"(\d{8})$")


def parse_report_date(stem: str) -> Optional[str]:
    """研报文件名末尾 8 位 YYYYMMDD -> ISO；无法解析返回 None。"""
    m = RE_REPORT_DATE.search(stem)
    if not m:
        return None
    s = m.group(1)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def broker_from_name(stem: str) -> Optional[str]:
    """研报文件名第二段为券商名：研报_<券商>_<主题>_<日期>。"""
    parts = stem.split("_")
    return parts[1] if len(parts) > 1 else None
