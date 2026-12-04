"""接入现有 pipeline 的分流钩子（可选适配器）。

职责边界
    * 文本型公告：原样委托 pipeline.clean_pdf._process_announcement，不改变既有行为。
    * 图像型公告：不伪造正文 chunk；先登记为 needs_ocr / image_only，OCR 结果以
      processed/ocr/<slug>/ 侧车保存，是否进入事实证据包仍由既有证据规则判定。
    * 复用 pipeline.paths.Paths / pipeline.io_utils / pipeline.pdf_utils 的约定；
      本钩子不重复造路径、日期、JSONL 读写逻辑。

在 clean_pdf.run 中的接入点（替换点）
    现有：ann_dir 内每个 PDF 直接调用 clean_pdf._process_announcement(...)。
    改为：调用 pipeline_hook.process_announcement(company, pdf, info, evidence_dir,
    paths, enable_ocr=False)，返回 (chunks, manifest) 与既有签名一致。
    enable_ocr=True 时才初始化 OCR 引擎；缺依赖时降级为 image_only，不阻断其余步骤。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

if __package__:
    from . import common, detect, ocr_pipeline
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import common, detect, ocr_pipeline  # type: ignore


def _delegate_text(company, pdf_path: Path, info: Optional[dict],
                   evidence_dir: Path):
    """延迟导入既有清洗逻辑，避免 OCR 子项目反向强依赖 clean_pdf。"""
    from pipeline import clean_pdf  # type: ignore

    return clean_pdf._process_announcement(company, pdf_path, info, evidence_dir)


def process_announcement(company, pdf_path: Path, info: Optional[dict],
                         evidence_dir: Path, paths, *,
                         enable_ocr: bool = False, dpi: int = 200,
                         max_pages: Optional[int] = None) -> tuple[list[dict], dict]:
    """公告 PDF 分流入口；返回 (chunks, manifest)，与 clean_pdf 既有契约一致。"""
    doc_id = pdf_path.stem
    detected = detect.classify_pdf(pdf_path)
    base = {
        "doc_id": doc_id,
        "doc_type": "announcement",
        "source_file": f"原始公告/{pdf_path.name}",
        "announcement_id": (info or {}).get("announcement_id"),
        "announce_date": (info or {}).get("announce_date"),
        "title": (info or {}).get("title"),
        "gist": (info or {}).get("gist"),
        "url": (info or {}).get("url"),
    }

    # 1) 文本层存在：走既有清洗路径，行为不变。
    if detected["kind"] == "text":
        return _delegate_text(company, pdf_path, info, evidence_dir)

    # 2) 混合版式：既有文本抽取只覆盖文本页；登记 detected_as=mixed，供后续逐页分流。
    if detected["kind"] == "mixed":
        chunks, manifest = _delegate_text(company, pdf_path, info, evidence_dir)
        manifest["detected_as"] = "mixed"
        manifest["detected_text_chars"] = detected["text_chars"]
        return chunks, manifest

    # 3) 图像型：默认只登记状态，不产出正文 chunk；OCR 侧车由批量脚本/reconcile 落地。
    manifest = {
        **base,
        "detected_as": detected["kind"],
        "image_evidence": detected["image_evidence"],
        "detected_text_chars": detected["text_chars"],
        "detected_page_count": detected["page_count"],
        "parse_status": common.STATUS_NEEDS_OCR,
        "ocr_required": True,
        "chunk_count": 0,
        "warnings": detected["warnings"],
    }

    if not enable_ocr:
        return [], manifest

    # 可选：现场 OCR。引擎缺失或单文件失败都不抛出到管道主流程，登记为失败/待 OCR。
    try:
        from . import ocr_engine  # type: ignore

        engine = ocr_engine.get_engine("rapidocr")
        meta = {**base, "company_code": company.code, "company_name": company.name,
                "doc_type": "announcement", "sha256": None}
        result = ocr_pipeline.process_document(
            pdf_path, meta, engine=engine, dpi=dpi, max_pages=max_pages,
            detected_kind=detected["kind"])

        ocr_dir = common.processed_ocr_dir(paths, company)
        json_path = ocr_dir / "ocr" / f"{doc_id}.json"
        txt_path = ocr_dir / "docs" / f"{doc_id}.ocr.txt"
        common.write_json(json_path, result)
        txt_path.parent.mkdir(parents=True, exist_ok=True)
        txt_path.write_text(result["full_text"], encoding="utf-8")

        manifest.update({
            "parse_status": result["ocr"]["status"],
            "ocr_json_path": str(json_path),
            "ocr_txt_path": str(txt_path),
            "ocr_confidence_mean": result["ocr"]["confidence_mean"],
            "ocr_text_char_count": result["ocr"]["text_char_count"],
        })
    except Exception as exc:  # noqa: BLE001 - 管道隔离：OCR 失败不影响文本型 PDF
        manifest["parse_status"] = common.STATUS_IMAGE_ONLY
        manifest["ocr_error"] = f"{type(exc).__name__}: {exc}"
    return [], manifest
