"""渲染页面 -> OCR -> 结构化 JSON 的主流程。

输入：原始 PDF 路径（只读）+ 公告清单元数据；输出：符合 schema 的结构化 dict。
产物落盘约定见 docs/PLAN.md；本模块不删除、不覆盖任何原始文件。
"""

from __future__ import annotations

import datetime as _dt
import sys
import time
from pathlib import Path
from typing import Optional

if __package__:
    from . import common, ocr_engine, structure
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import common, ocr_engine, structure  # type: ignore


def render_page_bgr(doc, page_no: int, dpi: int) -> tuple:
    """渲染第 page_no（1 起）为 BGR ndarray；返回 (ndarray, width, height)。"""
    import numpy as np
    import pymupdf
    from PIL import Image

    page = doc[page_no - 1]
    zoom = dpi / 72.0
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    rgb = np.asarray(img)
    return rgb[:, :, ::-1].copy(), pix.width, pix.height  # BGR


def process_document(pdf_path: Path, meta: dict, *, engine: ocr_engine.RapidOcrBackend,
                     dpi: int = 200, max_pages: Optional[int] = None,
                     start_page: int = 1, detected_kind: Optional[str] = None,
                     prior_status: Optional[str] = None) -> dict:
    """跑完整 OCR 流程，返回可序列化为 JSON 的结构化结果。"""
    import pymupdf

    started = time.perf_counter()
    warnings: list[str] = []
    pages_out: list[dict] = []
    all_tables: list[dict] = []
    all_amounts: list[dict] = []
    all_numbers: list[dict] = []
    all_text: list[str] = []

    doc = pymupdf.open(pdf_path)
    try:
        page_count = doc.page_count
        start = max(1, start_page)
        end = min(page_count, start + max_pages - 1) if max_pages else page_count
        if max_pages and end < page_count:
            warnings.append(
                f"仅 OCR 第 {start}-{end} 页（--start-page/--max-pages），共 {page_count} 页")

        for i in range(start, end + 1):
            t0 = time.perf_counter()
            image, w, h = render_page_bgr(doc, i, dpi)
            boxes = engine.ocr(image)
            boxes = [{**b, "bbox": structure.bbox_from_box(b["box"])} for b in boxes]
            blocks = structure.to_blocks(boxes, i)
            tables = structure.extract_tables(blocks, i)
            amounts = structure.extract_amounts(blocks, i)
            numbers = structure.extract_numbers(blocks, i)
            stats = structure.confidence_stats(blocks)
            page_text = "\n".join(b["text"] for b in sorted(blocks, key=lambda x: x["reading_order"]))

            pages_out.append({
                "page_no": i,
                "width_px": w,
                "height_px": h,
                "render_dpi": dpi,
                "elapsed_seconds": round(time.perf_counter() - t0, 3),
                "ocr_elapsed_seconds": None,  # RapidOCR 1.x 返回 elapse，2.x 见 engine_info
                "mean_confidence": stats["mean"],
                "block_count": stats["block_count"],
                "text_char_count": stats["text_char_count"],
                "blocks": blocks,
                "tables": tables,
                "amounts": amounts,
                "numeric_tokens": numbers,
                "page_text": page_text,
            })
            all_tables.extend(tables)
            all_amounts.extend(amounts)
            all_numbers.extend(numbers)
            all_text.append(page_text)
    finally:
        doc.close()

    elapsed = round(time.perf_counter() - started, 3)
    flat_blocks = [b for p in pages_out for b in p["blocks"]]
    conf = structure.confidence_stats(flat_blocks)
    ocr_ok = conf["text_char_count"] > 0 and (
        conf["mean"] is None or conf["mean"] >= 0.3
    )
    parse_status = common.STATUS_OCR_PARSED if ocr_ok else common.STATUS_OCR_FAILED

    result = {
        "schema_version": common.SCHEMA_VERSION,
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "document": {
            "doc_id": meta.get("doc_id") or pdf_path.stem,
            "company_code": meta.get("company_code"),
            "company_name": meta.get("company_name"),
            "doc_type": meta.get("doc_type", "announcement"),
            "source_file": meta.get("source_file") or f"原始公告/{pdf_path.name}",
            "source_path": str(pdf_path),
            "sha256": meta.get("sha256"),
            "announcement_id": meta.get("announcement_id"),
            "announce_date": meta.get("announce_date"),
            "title": meta.get("title"),
            "gist": meta.get("gist"),
            "url": meta.get("url"),
            "page_count": page_count,
            "detected_as": detected_kind,
        },
        "ocr": {
            **engine.engine_info(),
            "status": parse_status,
            "elapsed_seconds": elapsed,
            "render_dpi": dpi,
            "max_pages_applied": end - start + 1,
            "confidence_mean": conf["mean"],
            "confidence_min": conf["min"],
            "confidence_max": conf["max"],
            "block_count": conf["block_count"],
            "text_char_count": conf["text_char_count"],
            "table_count": len(all_tables),
            "amount_count": len(all_amounts),
            "numeric_count": len(all_numbers),
            "warnings": warnings,
        },
        "pages": pages_out,
        "tables": all_tables,
        "amounts": all_amounts,
        "numeric_tokens": all_numbers,
        "full_text": "\n\n".join(t for t in all_text if t),
        "manifest_patch": {
            "doc_id": meta.get("doc_id") or pdf_path.stem,
            "company_code": meta.get("company_code"),
            "doc_type": "announcement",
            "source_file": meta.get("source_file") or f"原始公告/{pdf_path.name}",
            "parse_status": parse_status,
            "prior_parse_status": prior_status,
            "ocr_required": True,
            "ocr_engine": engine.engine_info()["engine"],
            "announcement_id": meta.get("announcement_id"),
            "announce_date": meta.get("announce_date"),
            "title": meta.get("title"),
            "gist": meta.get("gist"),
            "url": meta.get("url"),
            "sha256": meta.get("sha256"),
            "page_count": page_count,
            "ocr_confidence_mean": conf["mean"],
            "ocr_text_char_count": conf["text_char_count"],
        },
    }
    return result


def find_raw_pdf(paths: common.Paths, company_code: str, doc_id: str) -> Optional[Path]:
    """按公司代码 + doc_id 在原始公告目录定位 PDF（只读）。"""
    company = paths.company_raw(company_code)
    cand = company.path / "原始公告" / f"{doc_id}.pdf"
    return cand if cand.exists() else None
