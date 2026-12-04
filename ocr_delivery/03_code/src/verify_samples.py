"""样例 OCR 结果自检：schema 必填字段、指标汇总、原始文件只读存在性。

读取 outputs/sample_ocr/*.ocr.json，校验结构并把汇总写入 outputs/verification_summary.json。
本脚本只读取派生 JSON 与检查原始 PDF 是否存在，不打开写入、不修改原始文件。
"""

from __future__ import annotations

import importlib.metadata
import json
import sys
from pathlib import Path

if __package__:
    from . import common
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import common  # type: ignore

REQUIRED_TOP = ["schema_version", "document", "ocr", "pages", "full_text", "manifest_patch"]
REQUIRED_DOC = ["doc_id", "doc_type", "source_file", "page_count", "detected_as"]
REQUIRED_OCR = ["engine", "status", "elapsed_seconds", "confidence_mean",
                "block_count", "text_char_count"]
REQUIRED_PATCH = ["doc_id", "parse_status", "prior_parse_status", "ocr_required"]


def _pkg_version(names: tuple[str, ...]) -> dict:
    out: dict[str, str] = {}
    for n in names:
        try:
            out[n] = importlib.metadata.version(n)
        except importlib.metadata.PackageNotFoundError:
            out[n] = "not-installed"
    return out


def main() -> None:
    sample_dir = common.OCR_ROOT / "outputs" / "sample_ocr"
    docs: list[dict] = []
    errors: list[str] = []

    for jf in sorted(sample_dir.glob("*.ocr.json")):
        d = json.loads(jf.read_text(encoding="utf-8"))
        problems = [k for k in REQUIRED_TOP if k not in d]
        problems += [f"document.{k}" for k in REQUIRED_DOC if k not in d["document"]]
        problems += [f"ocr.{k}" for k in REQUIRED_OCR if k not in d["ocr"]]
        problems += [f"manifest_patch.{k}" for k in REQUIRED_PATCH
                     if k not in d["manifest_patch"]]
        if problems:
            errors.append(f"{jf.name}: 缺字段 {problems}")

        source = Path(d["document"]["source_path"])
        docs.append({
            "doc_id": d["document"]["doc_id"],
            "company_code": d["document"]["company_code"],
            "title": d["document"]["title"],
            "source_exists": source.exists(),
            "pages_ocr": len(d["pages"]),
            "page_count_declared": d["document"]["page_count"],
            "status": d["ocr"]["status"],
            "elapsed_seconds": d["ocr"]["elapsed_seconds"],
            "confidence_mean": d["ocr"]["confidence_mean"],
            "confidence_min": d["ocr"]["confidence_min"],
            "block_count": d["ocr"]["block_count"],
            "text_char_count": d["ocr"]["text_char_count"],
            "table_count": d["ocr"]["table_count"],
            "amount_count": d["ocr"]["amount_count"],
            "numeric_count": d["ocr"].get("numeric_count", len(d.get("numeric_tokens", []))),
            "warnings": d["ocr"].get("warnings", []),
            "json": str(jf),
            "txt": str(jf.parent / (jf.name[:-5] + ".txt")),
        })

    report = {
        "python_version": sys.version.split()[0],
        "package_versions": _pkg_version((
            "pymupdf", "numpy", "pillow", "onnxruntime", "rapidocr-onnxruntime",
            "opencv-python", "shapely", "pyclipper", "PyYAML", "six",
        )),
        "sample_count": len(docs),
        "schema_errors": errors,
        "docs": docs,
        "aggregate": {
            "parsed": sum(1 for d in docs if d["status"] == "ocr_parsed"),
            "failed": sum(1 for d in docs if d["status"] != "ocr_parsed"),
            "total_blocks": sum(d["block_count"] for d in docs),
            "total_chars": sum(d["text_char_count"] for d in docs),
            "total_tables": sum(d["table_count"] for d in docs),
            "total_amounts": sum(d["amount_count"] for d in docs),
            "total_numbers": sum(d["numeric_count"] for d in docs),
        },
    }
    out = common.OCR_ROOT / "outputs" / "verification_summary.json"
    common.write_json(out, report)
    print(json.dumps({"sample_count": len(docs), "errors": errors,
                      "aggregate": report["aggregate"]}, ensure_ascii=False, indent=2))
    print(f"验证汇总: {out}")


if __name__ == "__main__":
    main()
