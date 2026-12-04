"""单文件 OCR：渲染 -> OCR -> 结构化 JSON + 纯文本。

示例（项目根目录下运行）：
    python -m ocr_image_pdf.src.run_single --company-code 300750 --doc-id 1225644965 --max-pages 1
    python -m ocr_image_pdf.src.run_single --pdf "D:\\...\\原始公告\\xxx.pdf" --max-pages 2
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__:
    from . import common, ocr_engine, ocr_pipeline
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import common, ocr_engine, ocr_pipeline  # type: ignore


def _resolve_company(paths, pdf: Path):
    for c in paths.companies():
        if (c.path / "原始公告" / pdf.name).exists():
            return c
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description="单文件扫描 PDF OCR 与结构化")
    ap.add_argument("--pdf", help="原始 PDF 路径（与 --company-code/--doc-id 二选一）")
    ap.add_argument("--company-code", help="公司代码，如 300750")
    ap.add_argument("--doc-id", help="公告 PDF 文件 stem（= 公告ID 时即文件名）")
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--max-pages", type=int, default=None, help="只 OCR N 页（试跑）")
    ap.add_argument("--start-page", type=int, default=1, help="起始页码（1 起），配合 --max-pages")
    ap.add_argument("--backend", default="rapidocr")
    ap.add_argument("--out-dir", default=str(common.OCR_ROOT / "outputs" / "sample_ocr"))
    ap.add_argument("--raw-root", help="覆盖原始数据根")
    args = ap.parse_args()

    paths = common.get_paths(raw_root=args.raw_root)

    if args.pdf:
        pdf = Path(args.pdf).resolve()
        company = _resolve_company(paths, pdf)
        doc_id = pdf.stem
    elif args.company_code and args.doc_id:
        company = paths.company_raw(args.company_code)
        pdf = ocr_pipeline.find_raw_pdf(paths, args.company_code, args.doc_id)
        if pdf is None:
            raise FileNotFoundError(f"原始 PDF 不存在: {args.company_code}/{args.doc_id}")
        doc_id = args.doc_id
    else:
        raise SystemExit("必须提供 --pdf，或同时提供 --company-code 与 --doc-id")

    csv_idx = common.load_announcement_csv(paths, company) if company else {}
    meta_row = csv_idx.get(doc_id, {})
    meta = {
        "doc_id": doc_id,
        "company_code": company.code if company else meta_row.get("company_code"),
        "company_name": company.name if company else None,
        "doc_type": "announcement",
        "source_file": f"原始公告/{pdf.name}",
        **meta_row,
    }

    try:
        engine = ocr_engine.get_engine(args.backend)
    except ocr_engine.OcrUnavailable as exc:
        print(f"[OCR 不可用] {exc}", file=sys.stderr)
        print("未改动任何原始文件；安装依赖后重试。", file=sys.stderr)
        raise SystemExit(2)

    result = ocr_pipeline.process_document(
        pdf, meta, engine=engine, dpi=args.dpi, max_pages=args.max_pages,
        start_page=args.start_page, detected_kind="image_only",
    )

    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = common.OCR_ROOT / out_dir
    json_path = common.write_json(out_dir / f"{doc_id}.ocr.json", result)
    txt_path = out_dir / f"{doc_id}.ocr.txt"
    txt_path.parent.mkdir(parents=True, exist_ok=True)
    txt_path.write_text(result["full_text"], encoding="utf-8")

    o = result["ocr"]
    print(json.dumps({
        "doc_id": doc_id,
        "status": o["status"],
        "elapsed_seconds": o["elapsed_seconds"],
        "confidence_mean": o["confidence_mean"],
        "blocks": o["block_count"],
        "text_chars": o["text_char_count"],
        "tables": o["table_count"],
        "amounts": o["amount_count"],
        "json": str(json_path),
        "txt": str(txt_path),
        "sample_text": result["full_text"][:300],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
