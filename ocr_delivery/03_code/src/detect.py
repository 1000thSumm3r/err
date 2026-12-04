"""扫描图像型 PDF 检测：区分文本型 / 纯图像型 / 混合型。

判定规则（与已核实事实口径一致）
    * 打开原始 PDF（只读），逐页统计 get_text() 字符数与页面内嵌图片数。
    * image_only：全文 0 文本字符，且每一页都至少含 1 张内嵌图（扫描件）。
    * mixed：部分页有文本、部分页为图片（混合版式，OCR 前需逐页分流）。
    * text：存在可抽取文本。

输出（默认写 ocr_image_pdf/outputs/inventory_image_pdf.json）：
    summary        按公司、检测类别、既有 parse_status、空 TXT 交叉计数
    items          每个被检 PDF 的检测结果 + 既有 manifest 状态 + 清单元数据

CLI:
    python ocr_image_pdf/src/detect.py
    python ocr_image_pdf/src/detect.py --companies 300750,688981 --out outputs/xxx.json
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from pathlib import Path
from typing import Optional

if __package__:
    from . import common
else:  # 支持 `python ocr_image_pdf/src/detect.py` 直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import common  # type: ignore


def classify_pdf(pdf_path: Path) -> dict:
    """返回 {kind, page_count, text_chars, pages, image_only_pages, warnings}。

    pymupdf 延迟导入：未安装时给出可操作提示，且不影响纯标准库的清单盘点。
    """
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - 环境兜底
        raise RuntimeError("未安装 PyMuPDF：pip install pymupdf") from exc

    pages: list[dict] = []
    doc = pymupdf.open(pdf_path)
    try:
        for i in range(doc.page_count):
            page = doc[i]
            text = page.get_text("text") or ""
            text_chars = len(text.strip())
            images = page.get_images(full=True)
            pages.append({
                "page_no": i + 1,
                "text_chars": text_chars,
                "image_count": len(images),
            })
    finally:
        doc.close()

    total_text = sum(p["text_chars"] for p in pages)
    image_pages = [p["page_no"] for p in pages if p["image_count"] >= 1]
    text_pages = [p["page_no"] for p in pages if p["text_chars"] > 0]

    if total_text == 0:
        # 无文本层即需 OCR；内嵌图缺失时仍可能是矢量扫描/整页 Form XObject，
        # 渲染成位图后 OCR 不受影响，仅在 image_evidence 里标注证据类型。
        kind = "image_only"
        embedded = len(image_pages) == len(pages) and pages
        image_evidence = "embedded_image" if embedded else "drawing_or_unknown"
        warnings = [] if embedded else [
            "无文本层且未检测到内嵌图片：可能为矢量扫描/整页 Form/损坏页，需人工复核",
        ]
    elif text_pages and image_pages and len(text_pages) < len(pages):
        kind = "mixed"
        image_evidence = "mixed_layout"
        warnings = []
    else:
        kind = "text"
        image_evidence = "text_layer"
        warnings = []

    return {
        "kind": kind,
        "image_evidence": image_evidence,
        "page_count": len(pages),
        "text_chars": total_text,
        "pages": pages,
        "image_pages": image_pages,
        "text_pages": text_pages,
        "warnings": warnings,
    }


def _txt_info(processed_dir: Path, doc_id: str) -> dict:
    """既有清洗 TXT 的路径、字节数与去空白字符数；只读，不修改、不删除。

    空 TXT 的判定以“去空白后 0 字符”为准：换行/空白占位也算空正文。
    """
    txt = processed_dir / "docs" / f"{doc_id}.txt"
    if not txt.exists():
        return {"txt_path": None, "txt_bytes": None, "stripped_chars": None,
                "empty_txt": None}
    size = txt.stat().st_size
    text = txt.read_text(encoding="utf-8", errors="replace")
    stripped = len(text.strip())
    return {"txt_path": str(txt), "txt_bytes": size, "stripped_chars": stripped,
            "empty_txt": stripped == 0}


def inventory(paths: common.Paths, company_filter: Optional[set[str]] = None) -> dict:
    rows: list[dict] = []
    cross: dict[str, dict] = {}

    for company in paths.companies():
        if company_filter and company.code not in company_filter:
            continue
        ann_dir = company.path / "原始公告"
        if not ann_dir.exists():
            continue

        manifest = common.load_manifest(
            common.processed_pdf_dir(paths, company) / "pdf_manifest.jsonl"
        )
        csv_idx = common.load_announcement_csv(paths, company)

        for pdf in sorted(ann_dir.glob("*.pdf")):
            doc_id = pdf.stem
            det = classify_pdf(pdf)
            prior = manifest.get(doc_id, {})
            meta = csv_idx.get(doc_id, {})
            txt = _txt_info(common.processed_pdf_dir(paths, company), doc_id)

            item = {
                "company_code": company.code,
                "company_name": company.name,
                "doc_id": doc_id,
                "source_rel": f"原始公告/{pdf.name}",
                "source_path": str(pdf),
                "sha256": meta.get("sha256"),
                "announcement_id": meta.get("announcement_id"),
                "announce_date": meta.get("announce_date"),
                "title": meta.get("title"),
                "gist": meta.get("gist"),
                "url": meta.get("url"),
                "declared_pages": meta.get("declared_pages"),
                "detected": det,
                "prior_parse_status": prior.get("parse_status"),
                "prior_chunk_count": prior.get("chunk_count"),
                "existing_txt": txt,
            }
            rows.append(item)

            key = f"{company.code}|{det['kind']}|{prior.get('parse_status') or 'no_manifest'}"
            cross.setdefault(key, {"count": 0, "empty_txt": 0})
            cross[key]["count"] += 1
            if txt["empty_txt"]:
                cross[key]["empty_txt"] += 1

    image_only = [r for r in rows if r["detected"]["kind"] == "image_only"]
    summary = {
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "raw_root": str(paths.raw_root),
        "total_announcement_pdf": len(rows),
        "image_only_count": len(image_only),
        "by_company": _count_by(image_only, "company_code"),
        "mislabeled_parsed_empty_txt": sum(
            1 for r in image_only
            if r["prior_parse_status"] == "parsed" and r["existing_txt"]["empty_txt"]
        ),
        "image_only_by_prior_status": _count_by(
            image_only, lambda r: r["prior_parse_status"] or "no_manifest"
        ),
        "cross_tab": cross,
    }
    return {"summary": summary, "items": rows}


def _count_by(rows: list[dict], key) -> dict:
    out: dict[str, int] = {}
    for r in rows:
        k = key(r) if callable(key) else r[key]
        out[str(k)] = out.get(str(k), 0) + 1
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="检测无文本层的扫描图像型公告 PDF")
    ap.add_argument("--companies", help="逗号分隔公司代码，缺省全部")
    ap.add_argument("--out", default=str(common.OCR_ROOT / "outputs" / "inventory_image_pdf.json"))
    ap.add_argument("--raw-root", help="覆盖原始数据根（默认 pipeline 配置）")
    args = ap.parse_args()

    paths = common.get_paths(raw_root=args.raw_root)
    filt = set(args.companies.split(",")) if args.companies else None
    report = inventory(paths, filt)

    out = Path(args.out)
    if not out.is_absolute():
        out = common.OCR_ROOT / out
    common.write_json(out, report)

    s = report["summary"]
    print(f"公告 PDF 总数: {s['total_announcement_pdf']}；image_only: {s['image_only_count']}")
    print(f"误标 parsed 且 TXT 为空: {s['mislabeled_parsed_empty_txt']}")
    print(f"按公司: {json.dumps(s['by_company'], ensure_ascii=False)}")
    print(f"按既有状态: {json.dumps(s['image_only_by_prior_status'], ensure_ascii=False)}")
    print(f"清单已写出: {out}")


if __name__ == "__main__":
    main()
