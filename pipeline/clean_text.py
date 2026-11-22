"""MD&A 文本规范化清洗（不做语义解析 / 不处理 PDF）。

原始 MD&A 为 utf-8 TXT。本模块只做“文本层”清洗：统一换行、折叠行内
空白、去除空行、保留段落结构，并统计字符/段落数。输出规范化 TXT 与
一个 mda_index.jsonl，供后续分块/检索使用。券商研报 PDF 不在本步处理。
"""

from __future__ import annotations

import re
from pathlib import Path

from .io_utils import write_csv, write_jsonl
from .paths import CompanyDir, Paths


def normalize_paragraphs(text: str) -> list[str]:
    """统一换行并返回非空段落（行内空白折叠）。"""
    out: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        p = re.sub(r"[ \t\u3000]+", " ", line).strip()
        if p:
            out.append(p)
    return out


def run(paths: Paths, company: CompanyDir) -> list[str]:
    tdir = company.path / "MD&A"
    if not tdir.exists():
        return []
    out_dir = paths.ensure_out("text", company)
    index_rows: list[dict] = []
    written: list[str] = []

    for src in sorted(tdir.glob("*_MDA.txt")):
        year = src.name[:4]
        paragraphs = normalize_paragraphs(src.read_text(encoding="utf-8"))
        if not paragraphs:
            continue
        clean = "\n".join(paragraphs)
        out_txt = out_dir / f"mda_{year}.txt"
        out_txt.write_text(clean, encoding="utf-8")
        written.append(str(out_txt))
        index_rows.append({
            "year": int(year),
            "source_file": src.name,
            "char_count": len(clean),
            "paragraph_count": len(paragraphs),
        })

    if index_rows:
        p = out_dir / "mda_index.jsonl"
        write_jsonl(p, index_rows)
        written.append(str(p))
    return written
