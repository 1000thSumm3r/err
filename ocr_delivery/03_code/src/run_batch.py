"""批量 OCR：对 inventory 中 image_only 的公告 PDF 逐个跑结构化 OCR。

默认只写派生产物到 processed/ocr/<slug>/，不触碰 D 盘原始文件。
    processed/ocr/<slug>/ocr/<doc_id>.json     结构化 OCR 结果
    processed/ocr/<slug>/docs/<doc_id>.ocr.txt OCR 纯文本
    processed/ocr/<slug>/ocr_manifest.jsonl    每个 OCR 文档的清单行

示例：
    python -m ocr_image_pdf.src.run_batch --dry-run            # 只列计划，不跑 OCR
    python -m ocr_image_pdf.src.run_batch --max-docs 3 --max-pages 2
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
import time
from pathlib import Path

if __package__:
    from . import common, ocr_engine, ocr_pipeline
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import common, ocr_engine, ocr_pipeline  # type: ignore


def _load_inventory(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"inventory 不存在: {path}（先运行 detect.py）")
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    ap = argparse.ArgumentParser(description="批量 OCR 扫描公告 PDF")
    ap.add_argument("--inventory", default=str(common.OCR_ROOT / "outputs" / "inventory_image_pdf.json"))
    ap.add_argument("--max-docs", type=int, default=None)
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--backend", default="rapidocr")
    ap.add_argument("--force", action="store_true", help="覆盖已成功的 OCR 结果")
    ap.add_argument("--dry-run", action="store_true", help="只输出计划，不初始化引擎、不写结果")
    ap.add_argument("--raw-root", help="覆盖原始数据根")
    args = ap.parse_args()

    paths = common.get_paths(raw_root=args.raw_root)
    inv_path = Path(args.inventory)
    if not inv_path.is_absolute():
        inv_path = common.OCR_ROOT / inv_path
    inv = _load_inventory(inv_path)

    companies = {c.code: c for c in paths.companies()}
    planned = [
        it for it in inv["items"]
        if it["detected"]["kind"] == "image_only" and it["company_code"] in companies
    ]
    planned = planned[:args.max_docs] if args.max_docs else planned

    report = {
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "dry_run": args.dry_run,
        "planned": len(planned),
        "docs": [],
    }

    if args.dry_run:
        for it in planned:
            report["docs"].append({
                "company_code": it["company_code"],
                "doc_id": it["doc_id"],
                "title": it["title"],
                "prior_parse_status": it["prior_parse_status"],
                "empty_txt": it["existing_txt"]["empty_txt"],
                "pages": it["detected"]["page_count"],
                "source_file": it["source_rel"],
            })
        out = common.OCR_ROOT / "outputs" / "batch_ocr_plan.json"
        common.write_json(out, report)
        print(f"dry-run 计划 {len(planned)} 个文档；计划: {out}")
        return

    engine = ocr_engine.get_engine(args.backend)
    manifests: dict[str, list[dict]] = {}
    t0 = time.perf_counter()

    for n, it in enumerate(planned, 1):
        company = companies[it["company_code"]]
        doc_id = it["doc_id"]
        pdf = Path(it["source_path"])
        meta = {
            "doc_id": doc_id,
            "company_code": company.code,
            "company_name": company.name,
            "doc_type": "announcement",
            "source_file": it["source_rel"],
            "announcement_id": it["announcement_id"],
            "announce_date": it["announce_date"],
            "title": it["title"],
            "gist": it["gist"],
            "url": it["url"],
            "sha256": it["sha256"],
        }
        ocr_dir = common.processed_ocr_dir(paths, company)
        json_path = ocr_dir / "ocr" / f"{doc_id}.json"
        txt_path = ocr_dir / "docs" / f"{doc_id}.ocr.txt"

        if json_path.exists() and not args.force:
            report["docs"].append({"doc_id": doc_id, "status": "already_exists",
                                   "json": str(json_path)})
            continue

        try:
            result = ocr_pipeline.process_document(
                pdf, meta, engine=engine, dpi=args.dpi, max_pages=args.max_pages,
                detected_kind=it["detected"]["kind"],
                prior_status=it["prior_parse_status"],
            )
            common.write_json(json_path, result)
            txt_path.parent.mkdir(parents=True, exist_ok=True)
            txt_path.write_text(result["full_text"], encoding="utf-8")

            patch = result["manifest_patch"]
            patch.update({
                "ocr_json_path": str(json_path),
                "ocr_txt_path": str(txt_path),
                "processed_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            })
            manifests.setdefault(company.code, []).append(patch)
            report["docs"].append({
                "doc_id": doc_id, "status": patch["parse_status"],
                "confidence_mean": patch["ocr_confidence_mean"],
                "text_chars": patch["ocr_text_char_count"],
                "json": str(json_path),
            })
            print(f"[{n}/{len(planned)}] {doc_id} -> {patch['parse_status']}")
        except Exception as exc:  # noqa: BLE001 - 单文档失败不阻断批量
            patch = {
                "doc_id": doc_id, "company_code": company.code,
                "doc_type": "announcement", "source_file": it["source_rel"],
                "parse_status": common.STATUS_OCR_FAILED,
                "prior_parse_status": it["prior_parse_status"],
                "ocr_required": True, "ocr_error": f"{type(exc).__name__}: {exc}",
            }
            manifests.setdefault(company.code, []).append(patch)
            report["docs"].append({"doc_id": doc_id, "status": common.STATUS_OCR_FAILED,
                                   "error": patch["ocr_error"]})
            print(f"[{n}/{len(planned)}] {doc_id} -> ocr_failed: {patch['ocr_error']}")

    for code, rows in manifests.items():
        company = companies[code]
        mdir = common.processed_ocr_dir(paths, company)
        mpath = mdir / "ocr_manifest.jsonl"
        with open(mpath, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    report["elapsed_seconds"] = round(time.perf_counter() - t0, 3)
    report["succeeded"] = sum(1 for d in report["docs"] if d["status"] == common.STATUS_OCR_PARSED)
    report["failed"] = sum(1 for d in report["docs"] if d["status"] == common.STATUS_OCR_FAILED)
    out = common.OCR_ROOT / "outputs" / "batch_ocr_report.json"
    common.write_json(out, report)
    print(json.dumps({k: report[k] for k in ("planned", "succeeded", "failed", "elapsed_seconds")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
