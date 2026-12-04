"""并行 OCR 跑批后的产物自检、质量抽查与报告落地。

读取 ``outputs/parallel_ocr_report.json`` 与最终 OCR JSON/TXT/manifest：
    * 校验 35 份最终 JSON 的必填字段、页数连续性、manifest 状态与原始 PDF 存在性；
    * 抽查至少 3 份（默认取页数最长的两份 + 信用评级报告 1225373020），
      输出逐页字数、置信度、空页/低置信页、乱码候选与文本摘录；
    * 把抽查证据写入 ``outputs/qa/``，并生成 ``parallel_ocr_report.md``。

本脚本只读 D 盘原始 PDF；所有写操作均在项目根 ``processed/ocr`` 与 ``ocr_image_pdf/outputs``。
"""

from __future__ import annotations

import csv
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Optional

import pymupdf
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ocr_image_pdf.src import common  # noqa: E402

REPORT_PATH = common.OCR_ROOT / "outputs" / "parallel_ocr_report.json"
QA_DIR = common.OCR_ROOT / "outputs" / "qa"
MD_PATH = common.OCR_ROOT / "outputs" / "parallel_ocr_report.md"

REQUIRED_TOP = ["schema_version", "document", "ocr", "pages", "full_text", "manifest_patch"]
REQUIRED_DOC = ["doc_id", "company_code", "company_name", "page_count", "detected_as"]
REQUIRED_OCR = ["engine", "status", "elapsed_seconds", "confidence_mean",
                "block_count", "text_char_count"]
REQUIRED_PATCH = ["doc_id", "parse_status", "prior_parse_status", "ocr_required",
                  "ocr_json_path", "ocr_txt_path"]


def _stats(values: list[float]) -> Optional[dict]:
    if not values:
        return None
    return {
        "min": round(min(values), 3),
        "max": round(max(values), 3),
        "mean": round(statistics.fmean(values), 3),
        "median": round(statistics.median(values), 3),
    }


def _excerpt(text: str, limit: int = 240) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    return compact[:limit]


def _empty_page_ink(source_path: str, empty_pages: list[int]) -> list[dict]:
    """只读渲染空 OCR 页，估算非白像素占比与内嵌图像数量，辅助判断空白/装饰页。"""
    if not empty_pages:
        return []
    ink: list[dict] = []
    with pymupdf.open(source_path) as doc:
        for page_no in empty_pages:
            page = doc[page_no - 1]
            pix = page.get_pixmap(dpi=72)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            gray = arr[:, :, :3].mean(axis=2)
            ink.append({
                "page_no": page_no,
                "nonwhite_ratio": round(float((gray < 245).mean()), 4),
                "image_count": len(page.get_images()),
            })
    return ink


def _load_final(report_doc: dict) -> dict:
    return json.loads(Path(report_doc["json"]).read_text(encoding="utf-8"))


def _schema_check(doc_id: str, final: dict) -> list[str]:
    problems = [k for k in REQUIRED_TOP if k not in final]
    problems += [f"document.{k}" for k in REQUIRED_DOC if k not in final.get("document", {})]
    problems += [f"ocr.{k}" for k in REQUIRED_OCR if k not in final.get("ocr", {})]
    problems += [f"manifest_patch.{k}" for k in REQUIRED_PATCH
                 if k not in final.get("manifest_patch", {})]
    doc = final.get("document", {})
    source = Path(doc.get("source_path", ""))
    if doc.get("source_path") and not source.exists():
        problems.append("source_missing")
    pages_ocr = len(final.get("pages", []))
    if pages_ocr != doc.get("page_count"):
        problems.append(f"page_count_mismatch: ocr={pages_ocr}, declared={doc.get('page_count')}")
    if final.get("ocr", {}).get("status") != common.STATUS_OCR_PARSED:
        problems.append(f"status={final.get('ocr', {}).get('status')}")
    return problems


def _qa_one(report_doc: dict, final: dict) -> dict:
    pages = final["pages"]
    page_stats: list[dict] = []
    for p in pages:
        text = p.get("page_text", "")
        stripped = text.strip()
        cjk = sum(1 for ch in stripped if "一" <= ch <= "鿿")
        conf = p.get("mean_confidence")
        page_stats.append({
            "page_no": p["page_no"],
            "chars": len(stripped),
            "cjk_chars": cjk,
            "replacement_chars": text.count("�"),
            "mean_confidence": conf,
            "block_count": p.get("block_count", 0),
            "empty": len(stripped) == 0,
            "low_confidence": conf is not None and conf < 0.60,
        })

    declared = final["document"]["page_count"]
    actual = {p["page_no"] for p in pages}
    missing = sorted(set(range(1, declared + 1)) - actual)
    empty_pages = [p["page_no"] for p in page_stats if p["empty"]]
    empty_ink = _empty_page_ink(final["document"].get("source_path", ""), empty_pages)
    low_conf_pages = [p["page_no"] for p in page_stats if p["low_confidence"]]
    replacement_pages = [p["page_no"] for p in page_stats if p["replacement_chars"] > 0]

    excerpts = {}
    if pages:
        middle = len(pages) // 2
        for label, idx in [("first", 0), ("middle", middle), ("last", len(pages) - 1)]:
            excerpts[label] = _excerpt(pages[idx].get("page_text", ""))

    char_stats = _stats([p["chars"] for p in page_stats])
    conf_values = [p["mean_confidence"] for p in page_stats if p["mean_confidence"] is not None]
    conf_stats = _stats(conf_values)

    findings: list[str] = []
    if missing:
        findings.append(f"缺页: {missing}")
    if empty_pages:
        ink_detail = "; ".join(
            f"p{x['page_no']} 非白占比={x['nonwhite_ratio']}, 图像={x['image_count']}"
            for x in empty_ink
        )
        findings.append(f"OCR 无文本块 {len(empty_pages)} 页: {empty_pages}；{ink_detail}；"
                        "可能为封面/分隔页或漏识，未做人工视觉核验")
    if low_conf_pages:
        findings.append(f"低置信(<0.60) {len(low_conf_pages)} 页: {low_conf_pages}")
    if replacement_pages:
        findings.append(f"含替换字符 � 的页: {replacement_pages}")
    if not findings:
        findings.append("未发现缺页、空页、低置信页或替换字符；文本摘录见证据 JSON。")

    qa = {
        "doc_id": final["document"]["doc_id"],
        "company_code": final["document"]["company_code"],
        "company_name": final["document"]["company_name"],
        "title": final["document"].get("title"),
        "page_count": declared,
        "pages_ocr": len(pages),
        "elapsed_seconds": final["ocr"]["elapsed_seconds"],
        "confidence_mean": final["ocr"]["confidence_mean"],
        "confidence_min": final["ocr"]["confidence_min"],
        "block_count": final["ocr"]["block_count"],
        "text_char_count": final["ocr"]["text_char_count"],
        "table_count": final["ocr"]["table_count"],
        "amount_count": final["ocr"]["amount_count"],
        "numeric_count": final["ocr"]["numeric_count"],
        "missing_pages": missing,
        "empty_pages": empty_pages,
        "empty_page_ink": empty_ink,
        "low_confidence_pages": low_conf_pages,
        "replacement_pages": replacement_pages,
        "char_stats": char_stats,
        "page_confidence_stats": conf_stats,
        "findings": findings,
        "excerpts": excerpts,
        "json": report_doc["json"],
        "txt": report_doc["txt"],
        "page_stats": page_stats,
    }

    QA_DIR.mkdir(parents=True, exist_ok=True)
    base = QA_DIR / f"{final['document']['doc_id']}_qa"
    common.write_json(base.with_suffix(".json"), qa)

    with base.with_suffix(".csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(page_stats[0].keys()) if page_stats else [])
        writer.writeheader()
        writer.writerows(page_stats)

    qa["evidence_json"] = str(base.with_suffix(".json"))
    qa["evidence_csv"] = str(base.with_suffix(".csv"))
    return qa


def _select_qa(report: dict) -> list[dict]:
    by_id = {d["doc_id"]: d for d in report["docs"]}
    longest = sorted(report["docs"], key=lambda d: d["page_count"], reverse=True)[:2]
    preferred = by_id.get("1225373020")
    selected: list[dict] = []
    for doc in longest + ([preferred] if preferred else []):
        if doc and doc["doc_id"] not in {x["doc_id"] for x in selected}:
            selected.append(doc)
    return selected[:4]


def main() -> None:
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    groups = report.get("groups", [])

    report["parameters"]["session_threads"] = next(
        (g.get("session_threads") for g in groups if g.get("session_threads")), None)
    cpu_means = [g["worker_cpu_mean"] for g in groups if g.get("worker_cpu_mean") is not None]
    cpu_maxes = [g["worker_cpu_max"] for g in groups if g.get("worker_cpu_max") is not None]
    report["parameters"]["worker_cpu_mean_pct"] = round(statistics.fmean(cpu_means), 1) if cpu_means else None
    report["parameters"]["worker_cpu_max_pct"] = round(max(cpu_maxes), 1) if cpu_maxes else None
    report["parameters"]["cached_groups"] = sum(1 for g in groups if g.get("cached"))

    schema_errors: dict[str, list[str]] = {}
    for report_doc in report["docs"]:
        final = _load_final(report_doc)
        problems = _schema_check(report_doc["doc_id"], final)
        if problems:
            schema_errors[report_doc["doc_id"]] = problems

    qa_docs: list[dict] = []
    for report_doc in _select_qa(report):
        final = _load_final(report_doc)
        qa_docs.append(_qa_one(report_doc, final))

    report["qa"] = {
        "selected_doc_ids": [q["doc_id"] for q in qa_docs],
        "schema_error_count": len(schema_errors),
        "schema_errors": schema_errors,
        "evidence_dir": str(QA_DIR),
        "docs": [{k: v for k, v in q.items() if k != "page_stats"} for q in qa_docs],
    }
    common.write_json(REPORT_PATH, report)

    # Markdown 摘要
    lines = [
        "# 并行 OCR 全量跑批报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 墙钟总耗时：{report['wall_seconds']:.3f} 秒",
        f"- 内存峰值：{report['memory_peak_mb']:.1f} MB",
        f"- 并行参数：worker={report['parameters']['workers']}，页组大小={report['parameters']['group_size']}，"
        f"DPI={report['parameters']['dpi']}，spawn 方式={report['parameters']['start_method']}",
        f"- onnxruntime 会话线程：{report['parameters']['session_threads']}",
        f"- 单 worker CPU 均值/峰值：{report['parameters'].get('worker_cpu_mean_pct')}% / "
        f"{report['parameters'].get('worker_cpu_max_pct')}%（1 核≈100%）",
        f"- 结果：成功 {report['counts']['succeeded_docs']} 份，失败 {report['counts']['failed_docs']} 份，"
        f"页组 {report['counts']['planned_groups']} 个，总页数 {report['counts']['total_pages']}",
        f"- 抽取：{report['counts']['total_chars']} 字、{report['counts']['total_blocks']} 文本块、"
        f"{report['counts']['total_tables']} 表格行组、{report['counts']['total_amounts']} 金额、"
        f"{report['counts']['total_numbers']} 裸数字",
        "",
        "## 逐文档清单",
        "",
        "| doc_id | 公司 | 页数 | 字数 | 平均置信度 | 最低置信度 | 耗时(s) | 表格 | 金额 | 数字 | 状态 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for d in report["docs"]:
        title = (d["title"] or "")[:24]
        lines.append(
            f"| {d['doc_id']} | {d['company_code']} {title} | {d['page_count']} | "
            f"{d['text_char_count']} | {d['confidence_mean']:.4f} | "
            f"{d['confidence_min']:.4f} | {d['elapsed_seconds']:.3f} | {d['table_count']} | "
            f"{d['amount_count']} | {d['numeric_count']} | {d['status']} |"
        )

    lines += ["", "## 抽查证据", ""]
    for q in qa_docs:
        lines += [
            f"### {q['doc_id']}（{q['company_code']}，{q['page_count']} 页）",
            f"- 标题：{q['title']}",
            f"- 字数/文本块：{q['text_char_count']} / {q['block_count']}；置信度：mean={q['confidence_mean']:.4f}，min={q['confidence_min']:.4f}",
            f"- 空页：{q['empty_pages'] or '无'}；低置信页：{q['low_confidence_pages'] or '无'}；替换字符页：{q['replacement_pages'] or '无'}",
            f"- 逐页字数统计：{q['char_stats']}",
            f"- 证据 JSON：`{q['evidence_json']}`",
            f"- 逐页 CSV：`{q['evidence_csv']}`",
            "- 发现：" + "；".join(q["findings"]),
            "",
        ]

    lines += [
        "## 边界说明",
        "",
        "- 表格为 OCR 文本框坐标启发式重建，非版面模型；金额规则保守，无币种/单位的报表数字进入 `numeric_tokens`。",
        "- 置信度为 RapidOCR 模型自评分，未做人工 CER/WER；未做去倾斜、二值化去噪或印章滤除。",
        "- 文档 `elapsed_seconds` 是各页组 OCR 推理耗时之和；顶部墙钟总耗时是并行端到端时间，不等于任一文档的独占墙钟。",
        "- onnxruntime 会话线程固定为 1，并行驱动同时关闭 OpenCV 线程池；worker CPU 为 psutil 200ms 采样，均值约 0.77 核，瞬时峰值受页面预处理与采样窗影响。",
        "- D 盘原始 PDF 全程只读；本脚本与并行驱动只写 `processed/ocr/` 与 `ocr_image_pdf/outputs/`。",
    ]
    MD_PATH.write_text("\n".join(lines), encoding="utf-8")
    common.write_json(REPORT_PATH, report)

    print(json.dumps({
        "succeeded": report["counts"]["succeeded_docs"],
        "failed": report["counts"]["failed_docs"],
        "schema_errors": len(schema_errors),
        "qa_docs": [q["doc_id"] for q in qa_docs],
        "report": str(REPORT_PATH),
        "markdown": str(MD_PATH),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
