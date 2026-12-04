"""parse_status 精确修正：把无文本层公告从 parsed/metadata_only 改为 OCR 新状态。

安全约束
    * 默认 dry-run：只在 ocr_image_pdf/outputs/ 写预览，不改动 processed/ 与 D 盘原始数据。
    * --apply 也只新建派生目录 processed/ocr_status/<slug>/，不覆盖既有 processed/pdf 清单；
      不删除、不移动、不重命名任何既有 TXT / PDF（包括那 13 个空 TXT，原样保留并登记）。
    * 空 TXT 的处理：保留原文件作为痕迹；OCR 成功后以 processed/ocr/<slug>/docs/*.ocr.txt
      作为正文来源，并在修正清单里用 ocr_txt_path 指向它，而非覆盖空 TXT。

修正规则
    * 检测为 image_only 且既有 status=parsed、TXT 为空 -> needs_ocr（误标，高优先级）
    * 检测为 image_only 且既有 status=metadata_only          -> image_only
    * 已存在 OCR 清单行                                      -> 沿用 ocr_parsed/ocr_failed
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from pathlib import Path

if __package__:
    from . import common
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import common  # type: ignore


def _load_jsonl(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    out: dict[str, dict] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                row = json.loads(line)
                out[row.get("doc_id", "")] = row
    return out


def reconcile(paths, inv: dict, apply: bool) -> dict:
    items = {
        (it["company_code"], it["doc_id"]): it
        for it in inv["items"] if it["detected"]["kind"] == "image_only"
    }
    companies = {c.code: c for c in paths.companies()}
    corrected_by_company: dict[str, list[dict]] = {}
    status_map: list[dict] = []
    summary = {"image_only": 0, "needs_ocr": 0, "image_only_status": 0,
               "ocr_parsed": 0, "ocr_failed": 0, "empty_txt_preserved": 0}

    for code, company in companies.items():
        orig = _load_jsonl(common.processed_pdf_dir(paths, company) / "pdf_manifest.jsonl")
        ocr = _load_jsonl(common.processed_ocr_dir(paths, company) / "ocr_manifest.jsonl")
        corrected: list[dict] = []

        # 1) 既有清单行逐条修正
        for doc_id, row in orig.items():
            item = items.get((code, doc_id))
            out = dict(row)
            if item is None:
                corrected.append(out)
                continue

            prior = row.get("parse_status")
            ocr_row = ocr.get(doc_id)
            if ocr_row:
                new_status = ocr_row.get("parse_status", common.STATUS_OCR_PARSED)
            elif prior == "parsed" and item["existing_txt"]["empty_txt"]:
                new_status = common.STATUS_NEEDS_OCR
            elif prior == common.STATUS_IMAGE_ONLY:
                new_status = common.STATUS_IMAGE_ONLY
            else:
                new_status = common.STATUS_IMAGE_ONLY

            det = item["detected"]
            out.update({
                "prior_parse_status": prior,
                "parse_status": new_status,
                "detected_as": det["kind"],
                "ocr_required": True,
                "ocr_priority": "high" if new_status == common.STATUS_NEEDS_OCR else "medium",
                "page_count_detected": det["page_count"],
                "text_chars_detected": det["text_chars"],
                "image_pages_detected": det["image_pages"],
                "existing_txt_path": item["existing_txt"]["txt_path"],
                "existing_txt_bytes": item["existing_txt"]["txt_bytes"],
                "empty_txt": item["existing_txt"]["empty_txt"],
                "announcement_id": item["announcement_id"],
                "announce_date": item["announce_date"],
                "title": item["title"],
                "gist": item["gist"],
                "url": item["url"],
                "sha256": item["sha256"],
                "txt_handling": "原始空 TXT 保留不删；OCR 正文走 processed/ocr 侧车，修正清单只做指针与状态",
            })
            if ocr_row:
                out.update({
                    "ocr_json_path": ocr_row.get("ocr_json_path"),
                    "ocr_txt_path": ocr_row.get("ocr_txt_path"),
                    "ocr_confidence_mean": ocr_row.get("ocr_confidence_mean"),
                    "ocr_text_char_count": ocr_row.get("ocr_text_char_count"),
                })

            corrected.append(out)
            status_map.append({
                "company_code": code, "doc_id": doc_id,
                "prior_parse_status": prior, "new_parse_status": new_status,
                "empty_txt": item["existing_txt"]["empty_txt"],
                "ocr_priority": out["ocr_priority"],
                "ocr_json_path": out.get("ocr_json_path"),
            })
            summary["image_only"] += 1
            if new_status == common.STATUS_NEEDS_OCR:
                summary["needs_ocr"] += 1
            elif new_status == common.STATUS_OCR_PARSED:
                summary["ocr_parsed"] += 1
            elif new_status == common.STATUS_OCR_FAILED:
                summary["ocr_failed"] += 1
            else:
                summary["image_only_status"] += 1
            if item["existing_txt"]["empty_txt"]:
                summary["empty_txt_preserved"] += 1

        # 2) inventory 中存在、但既有清单缺失的图像 PDF，补登记为 image_only
        for (c_code, doc_id), item in items.items():
            if c_code != code or doc_id in orig:
                continue
            row = {
                "doc_id": doc_id, "doc_type": "announcement",
                "source_file": item["source_rel"],
                "prior_parse_status": None, "parse_status": common.STATUS_IMAGE_ONLY,
                "detected_as": item["detected"]["kind"], "ocr_required": True,
                "ocr_priority": "medium", "registered_by": "reconcile_missing_manifest",
                "announcement_id": item["announcement_id"],
                "announce_date": item["announce_date"], "title": item["title"],
                "gist": item["gist"], "url": item["url"], "sha256": item["sha256"],
            }
            corrected.append(row)
            status_map.append({
                "company_code": code, "doc_id": doc_id, "prior_parse_status": None,
                "new_parse_status": common.STATUS_IMAGE_ONLY, "empty_txt": False,
                "ocr_priority": "medium", "ocr_json_path": None,
            })

        corrected_by_company[code] = corrected

    return {"summary": summary, "corrected": corrected_by_company, "status_map": status_map}


def main() -> None:
    ap = argparse.ArgumentParser(description="修正图像型 PDF 的 parse_status（默认 dry-run）")
    ap.add_argument("--inventory", default=str(common.OCR_ROOT / "outputs" / "inventory_image_pdf.json"))
    ap.add_argument("--apply", action="store_true", help="写入 processed/ocr_status（不覆盖既有清单/TXT）")
    ap.add_argument("--raw-root", help="覆盖原始数据根")
    args = ap.parse_args()

    paths = common.get_paths(raw_root=args.raw_root)
    inv_path = Path(args.inventory)
    if not inv_path.is_absolute():
        inv_path = common.OCR_ROOT / inv_path
    inv = json.loads(inv_path.read_text(encoding="utf-8"))

    result = reconcile(paths, inv, apply=args.apply)

    root = paths.out_root / "ocr_status" if args.apply else common.OCR_ROOT / "outputs" / "reconcile_preview"
    written: list[str] = []
    for code, rows in result["corrected"].items():
        cdir = root / code
        cdir.mkdir(parents=True, exist_ok=True)
        mpath = cdir / "pdf_manifest.jsonl"
        with open(mpath, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        written.append(str(mpath))

    smap = root / "status_map.jsonl"
    smap.parent.mkdir(parents=True, exist_ok=True)
    with open(smap, "w", encoding="utf-8") as f:
        for row in result["status_map"]:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    written.append(str(smap))

    summary = {**result["summary"], "applied": args.apply, "written": written,
               "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds")}
    report = common.OCR_ROOT / "outputs" / ("reconcile_report.json" if args.apply else "reconcile_preview_report.json")
    common.write_json(report, summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
