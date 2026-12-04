"""全量并行 OCR：页组任务 + 多进程 worker + 文档级合并。

设计约束
    * 只读 D 盘原始 PDF；派生产物只写 processed/ocr/<slug>/ 与 ocr_image_pdf/outputs/。
    * 并行度交给多进程；每个 onnxruntime SessionOptions 强制
      intra_op_num_threads=1、inter_op_num_threads=1，避免“多进程 × 每进程多线程”超卖。
    * 任务粒度为页组：长文档按 group_size 拆分；同一 doc_id 的页组完成后合并为与
      run_batch 完全同 schema 的最终 JSON / TXT / manifest 行。
    * 断点续跑：最终成功产物存在则跳过；页组 JSON 存在且成功则复用，不重复 OCR。

运行（项目根目录）：
    python -m ocr_image_pdf.src.run_parallel
    python -m ocr_image_pdf.src.run_parallel --workers 13 --group-size 10 --dpi 200
    python -m ocr_image_pdf.src.run_parallel --max-docs 2 --workers 2   # 小批量冒烟
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import multiprocessing as mp
import os
import statistics
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ocr_image_pdf.src import common, structure  # noqa: E402

# ---------------------------------------------------------------- 进程级单线程约束
_ENGINE = None
_SESSION_THREADS: Optional[dict] = None


def _patch_ort_single_thread() -> dict:
    """在每个 worker 进程内、创建 onnxruntime Session 前，把 SessionOptions 强制为单线程。

    RapidOCR 1.2.3 的 OrtInferSession 自建 SessionOptions 且未暴露线程参数；
    这里包装 SessionOptions.__init__，在其默认值基础上覆盖 intra/inter_op_num_threads=1。
    """
    global _SESSION_THREADS
    import onnxruntime as ort

    if not getattr(ort.SessionOptions, "__argmin_thread_patched__", False):
        orig_init = ort.SessionOptions.__init__

        def _init(self, *args, **kwargs):
            orig_init(self, *args, **kwargs)
            self.intra_op_num_threads = 1
            self.inter_op_num_threads = 1

        ort.SessionOptions.__init__ = _init
        ort.SessionOptions.__argmin_thread_patched__ = True

    # 探针：确认新构造的 SessionOptions 读到的线程数为 1。
    probe = ort.SessionOptions()
    _SESSION_THREADS = {
        "intra_op_num_threads": probe.intra_op_num_threads,
        "inter_op_num_threads": probe.inter_op_num_threads,
    }
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("MKL_NUM_THREADS", "1")
    try:
        import cv2

        cv2.setNumThreads(0)
        cv2.ocl.setUseOpenCL(False)
    except Exception:  # noqa: BLE001 - OpenCV 不可用时不阻断 ORT 单线程约束
        pass
    return _SESSION_THREADS


def _get_engine():
    global _ENGINE
    if _ENGINE is None:
        _patch_ort_single_thread()
        from ocr_image_pdf.src import ocr_engine

        _ENGINE = ocr_engine.get_engine("rapidocr")
    return _ENGINE


def _rss_mb() -> Optional[float]:
    try:
        import psutil

        return round(psutil.Process().memory_info().rss / 1024 / 1024, 1)
    except Exception:  # noqa: BLE001 - 监控失败不影响 OCR 主流程
        return None


# ---------------------------------------------------------------- 页组 worker
def _start_cpu_monitor() -> tuple[threading.Thread, threading.Event, list[float]]:
    import psutil

    proc = psutil.Process()
    proc.cpu_percent(interval=None)
    samples: list[float] = []
    stop = threading.Event()

    def _sample() -> None:
        while not stop.wait(0.2):
            samples.append(proc.cpu_percent(interval=None))

    thread = threading.Thread(target=_sample, daemon=True)
    thread.start()
    return thread, stop, samples


def _worker_run_group(task: dict) -> dict:
    """顶层可 pickle 的 worker 入口；输入输出均为 JSON 基本类型。"""
    group_path = Path(task["group_path"])
    cached: Optional[dict] = None
    if group_path.exists() and not task["force"]:
        try:
            cached = json.loads(group_path.read_text(encoding="utf-8"))
            if cached.get("ocr", {}).get("status") == common.STATUS_OCR_PARSED:
                return _summary_from_result(task, cached, cached_path=str(group_path),
                                            cached=True)
        except Exception:  # noqa: BLE001 - 缓存损坏则重跑
            cached = None

    started = time.perf_counter()
    cpu_thread, cpu_stop, cpu_samples = _start_cpu_monitor()
    try:
        from ocr_image_pdf.src import ocr_pipeline

        engine = _get_engine()
        meta = dict(task["meta"])
        result = ocr_pipeline.process_document(
            Path(task["source_path"]), meta, engine=engine,
            dpi=task["dpi"], max_pages=task["max_pages"],
            start_page=task["start_page"], detected_kind="image_only",
            prior_status=task["prior_status"],
        )
        group_path.parent.mkdir(parents=True, exist_ok=True)
        common.write_json(group_path, result)
        summary = _summary_from_result(task, result, cached_path=str(group_path), cached=False)
        cpu_stop.set()
        cpu_thread.join(timeout=1)
        summary["worker_cpu_max"] = round(max(cpu_samples), 1) if cpu_samples else None
        summary["worker_cpu_mean"] = round(statistics.fmean(cpu_samples), 1) if cpu_samples else None
        return summary
    except Exception as exc:  # noqa: BLE001 - 单页组失败不阻断其他任务
        cpu_stop.set()
        cpu_thread.join(timeout=1)
        return {
            "task_id": task["task_id"], "doc_id": task["doc_id"],
            "company_code": task["company_code"], "group_index": task["group_index"],
            "group_count": task["group_count"], "status": common.STATUS_OCR_FAILED,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "group_path": str(group_path), "cached": False,
            "worker_pid": os.getpid(), "peak_rss_mb": _rss_mb(),
            "session_threads": _SESSION_THREADS,
            "worker_cpu_max": round(max(cpu_samples), 1) if cpu_samples else None,
            "worker_cpu_mean": round(statistics.fmean(cpu_samples), 1) if cpu_samples else None,
            "error_type": type(exc).__name__,
            "error_message": str(exc)[:500],
            "traceback": traceback.format_exc()[-1000:],
            "pages": [], "confidence_mean": None, "confidence_min": None,
            "block_count": 0, "text_char_count": 0, "table_count": 0,
            "amount_count": 0, "numeric_count": 0,
        }


def _summary_from_result(task: dict, result: dict, cached_path: str,
                         cached: bool) -> dict:
    o = result["ocr"]
    pages = [{
        "page_no": p["page_no"],
        "mean_confidence": p["mean_confidence"],
        "block_count": p["block_count"],
        "text_char_count": p["text_char_count"],
        "empty": p["text_char_count"] == 0,
    } for p in result["pages"]]
    return {
        "task_id": task["task_id"], "doc_id": task["doc_id"],
        "company_code": task["company_code"], "group_index": task["group_index"],
        "group_count": task["group_count"], "status": o["status"],
        "elapsed_seconds": o["elapsed_seconds"], "group_path": cached_path,
        "cached": cached, "worker_pid": os.getpid(), "peak_rss_mb": _rss_mb(),
        "session_threads": _SESSION_THREADS,
        "worker_cpu_max": None, "worker_cpu_mean": None,
        "pages": pages,
        "confidence_mean": o["confidence_mean"], "confidence_min": o["confidence_min"],
        "block_count": o["block_count"], "text_char_count": o["text_char_count"],
        "table_count": o["table_count"], "amount_count": o["amount_count"],
        "numeric_count": o.get("numeric_count", len(result.get("numeric_tokens", []))),
        "error_type": None, "error_message": None,
    }


# ---------------------------------------------------------------- 任务拆分
def _build_tasks(inv: dict, paths, group_size: int, dpi: int, force: bool,
                 max_docs: Optional[int]) -> list[dict]:
    companies = {c.code: c for c in paths.companies()}
    tasks: list[dict] = []
    picked = [i for i in inv["items"] if i["detected"]["kind"] == "image_only"]
    picked = picked[:max_docs] if max_docs else picked

    for item in picked:
        company = companies.get(item["company_code"])
        slug = company.slug if company else f"{item['company_code']}_{item['company_name']}"
        ocr_dir = common.processed_ocr_dir(paths, company) if company else paths.out_root / "ocr" / slug
        pages = item["detected"]["page_count"]
        group_count = math.ceil(pages / group_size)
        meta = {
            "doc_id": item["doc_id"],
            "company_code": item["company_code"],
            "company_name": item["company_name"],
            "doc_type": "announcement",
            "source_file": item["source_rel"],
            "source_path": item["source_path"],
            "sha256": item["sha256"],
            "announcement_id": item["announcement_id"],
            "announce_date": item["announce_date"],
            "title": item["title"],
            "gist": item["gist"],
            "url": item["url"],
            "page_count": pages,
            "detected_as": "image_only",
        }
        for gi, start in enumerate(range(1, pages + 1, group_size)):
            max_pages = min(group_size, pages - start + 1)
            group_dir = ocr_dir / "groups"
            tasks.append({
                "task_id": f"{item['doc_id']}-g{gi:02d}",
                "doc_id": item["doc_id"],
                "company_code": item["company_code"],
                "company_name": item["company_name"],
                "slug": slug,
                "ocr_dir": str(ocr_dir),
                "source_path": item["source_path"],
                "prior_status": item["prior_parse_status"],
                "meta": meta,
                "start_page": start, "max_pages": max_pages,
                "group_index": gi, "group_count": group_count,
                "dpi": dpi, "force": force,
                "group_path": str(group_dir / f"{item['doc_id']}__g{gi:02d}.json"),
            })
    return tasks


# ---------------------------------------------------------------- 文档合并
def _merge_doc(task_items: list[dict], summaries: list[dict], paths, force: bool) -> dict:
    """合并同一 doc_id 的页组结果；返回最终结果 dict 与写盘路径。"""
    task = task_items[0]
    slug = task["slug"]
    ocr_dir = Path(task["ocr_dir"])
    json_path = ocr_dir / "ocr" / f"{task['doc_id']}.json"
    txt_path = ocr_dir / "docs" / f"{task['doc_id']}.ocr.txt"

    existing = None
    if json_path.exists() and not force:
        try:
            existing = json.loads(json_path.read_text(encoding="utf-8"))
            if existing.get("ocr", {}).get("status") == common.STATUS_OCR_PARSED:
                return existing, json_path, txt_path, "resumed_final"
        except Exception:  # noqa: BLE001
            existing = None

    groups = sorted(summaries, key=lambda s: s["group_index"])
    group_results: list[dict] = []
    for g in groups:
        p = Path(g["group_path"])
        if p.exists():
            group_results.append(json.loads(p.read_text(encoding="utf-8")))

    pages: list[dict] = []
    tables: list[dict] = []
    amounts: list[dict] = []
    numbers: list[dict] = []
    blocks: list[dict] = []
    elapsed: list[float] = []
    warnings: list[str] = []
    failed_groups = [g for g in groups if g["status"] != common.STATUS_OCR_PARSED]

    for gr in group_results:
        pages.extend(gr["pages"])
        tables.extend(gr.get("tables", []))
        amounts.extend(gr.get("amounts", []))
        numbers.extend(gr.get("numeric_tokens", []))
        for p in gr["pages"]:
            blocks.extend(p["blocks"])
        elapsed.append(gr["ocr"]["elapsed_seconds"])
        warnings.extend(gr["ocr"].get("warnings", []))

    pages.sort(key=lambda p: p["page_no"])
    full_text = "\n\n".join(p["page_text"] for p in pages)
    conf = structure.confidence_stats(blocks)
    ok = not failed_groups and conf["block_count"] > 0 and (
        conf["mean"] is None or conf["mean"] >= 0.3
    )
    status = common.STATUS_OCR_PARSED if ok else common.STATUS_OCR_FAILED
    if failed_groups:
        warnings.append(f"{len(failed_groups)}/{len(groups)} 个页组失败："
                        + ", ".join(g["task_id"] for g in failed_groups))

    first_doc = group_results[0]["document"] if group_results else dict(task["meta"])
    engine_info = group_results[0]["ocr"] if group_results else {}
    result = {
        "schema_version": common.SCHEMA_VERSION,
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "document": {
            **first_doc,
            "doc_id": task["doc_id"],
            "company_code": task["company_code"],
            "company_name": task["company_name"],
            "page_count": task["meta"]["page_count"],
            "detected_as": "image_only",
        },
        "ocr": {
            "engine": engine_info.get("engine", "RapidOCR"),
            "flavor": engine_info.get("flavor"),
            "package": engine_info.get("package"),
            "package_version": engine_info.get("package_version"),
            "runtime": engine_info.get("runtime"),
            "runtime_version": engine_info.get("runtime_version"),
            "language": engine_info.get("language"),
            "offline": engine_info.get("offline", True),
            "providers": engine_info.get("providers"),
            "status": status,
            "elapsed_seconds": round(sum(elapsed), 3),
            "group_elapsed_seconds": [round(e, 3) for e in elapsed],
            "render_dpi": task["dpi"],
            "max_pages_applied": len(pages),
            "confidence_mean": conf["mean"],
            "confidence_min": conf["min"],
            "confidence_max": conf["max"],
            "block_count": conf["block_count"],
            "text_char_count": conf["text_char_count"],
            "table_count": len(tables),
            "amount_count": len(amounts),
            "numeric_count": len(numbers),
            "warnings": warnings,
        },
        "pages": pages,
        "tables": tables,
        "amounts": amounts,
        "numeric_tokens": numbers,
        "full_text": full_text,
        "manifest_patch": {
            "doc_id": task["doc_id"],
            "company_code": task["company_code"],
            "doc_type": "announcement",
            "source_file": task["meta"]["source_file"],
            "parse_status": status,
            "prior_parse_status": task["prior_status"],
            "ocr_required": True,
            "ocr_engine": "RapidOCR",
            "announcement_id": task["meta"].get("announcement_id"),
            "announce_date": task["meta"].get("announce_date"),
            "title": task["meta"].get("title"),
            "gist": task["meta"].get("gist"),
            "url": task["meta"].get("url"),
            "sha256": task["meta"].get("sha256"),
            "page_count": task["meta"]["page_count"],
            "ocr_confidence_mean": conf["mean"],
            "ocr_text_char_count": conf["text_char_count"],
            "ocr_json_path": str(json_path),
            "ocr_txt_path": str(txt_path),
            "ocr_group_count": task["group_count"],
            "ocr_group_completed": len(group_results),
        },
    }

    json_path.parent.mkdir(parents=True, exist_ok=True)
    txt_path.parent.mkdir(parents=True, exist_ok=True)
    common.write_json(json_path, result)
    txt_path.write_text(full_text, encoding="utf-8")
    return result, json_path, txt_path, "written" if ok else "written_failed"


# ---------------------------------------------------------------- 内存监控
class MemoryMonitor:
    def __init__(self) -> None:
        self.peak_mb: float = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _sample(self) -> None:
        import psutil

        proc = psutil.Process()
        while not self._stop.is_set():
            try:
                rss = proc.memory_info().rss
                for child in proc.children(recursive=True):
                    try:
                        rss += child.memory_info().rss
                    except Exception:  # noqa: BLE001
                        pass
                self.peak_mb = max(self.peak_mb, round(rss / 1024 / 1024, 1))
            except Exception:  # noqa: BLE001
                pass
            self._stop.wait(1.0)

    def __enter__(self) -> "MemoryMonitor":
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)


def main() -> None:
    ap = argparse.ArgumentParser(description="并行全量 OCR 图像型公告 PDF")
    ap.add_argument("--inventory", default=str(common.OCR_ROOT / "outputs" / "inventory_image_pdf.json"))
    ap.add_argument("--workers", type=int, default=13, choices=range(1, 15))
    ap.add_argument("--group-size", type=int, default=10)
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--max-docs", type=int, default=None)
    ap.add_argument("--force", action="store_true", help="忽略已有成功产物，重跑")
    ap.add_argument("--raw-root", help="覆盖原始数据根")
    args = ap.parse_args()

    paths = common.get_paths(raw_root=args.raw_root)
    inv_path = Path(args.inventory)
    if not inv_path.is_absolute():
        inv_path = common.OCR_ROOT / inv_path
    inv = json.loads(inv_path.read_text(encoding="utf-8"))

    tasks = _build_tasks(inv, paths, args.group_size, args.dpi, args.force, args.max_docs)
    by_doc: dict[str, list[dict]] = {}
    for t in tasks:
        by_doc.setdefault(t["doc_id"], []).append(t)

    started = time.perf_counter()
    monitor = MemoryMonitor()
    summaries: list[dict] = []
    with monitor:
        ctx = mp.get_context("spawn")
        with ctx.Pool(processes=args.workers) as pool:
            for summary in pool.imap_unordered(_worker_run_group, tasks, chunksize=1):
                summaries.append(summary)
                print(f"[{summary['group_index'] + 1}/{summary['group_count']}] "
                      f"{summary['doc_id']} -> {summary['status']} "
                      f"({summary['elapsed_seconds']}s, rss={summary['peak_rss_mb']}MB)")

    # 文档级合并与 manifest
    doc_results: list[dict] = []
    manifest_by_slug: dict[str, tuple[str, list[dict]]] = {}
    for doc_id, doc_tasks in by_doc.items():
        doc_summaries = [s for s in summaries if s["doc_id"] == doc_id]
        result, json_path, txt_path, state = _merge_doc(doc_tasks, doc_summaries, paths, args.force)
        patch = result["manifest_patch"]
        doc_results.append({
            "doc_id": doc_id,
            "company_code": result["document"]["company_code"],
            "company_name": result["document"]["company_name"],
            "title": result["document"]["title"],
            "page_count": result["document"]["page_count"],
            "status": result["ocr"]["status"],
            "state": state,
            "elapsed_seconds": result["ocr"]["elapsed_seconds"],
            "group_count": len(doc_tasks),
            "groups_completed": len([s for s in doc_summaries if s["group_path"]]),
            "confidence_mean": result["ocr"]["confidence_mean"],
            "confidence_min": result["ocr"]["confidence_min"],
            "block_count": result["ocr"]["block_count"],
            "text_char_count": result["ocr"]["text_char_count"],
            "table_count": result["ocr"]["table_count"],
            "amount_count": result["ocr"]["amount_count"],
            "numeric_count": result["ocr"]["numeric_count"],
            "empty_pages": [p["page_no"] for p in result["pages"] if p["text_char_count"] == 0],
            "low_conf_pages": [p["page_no"] for p in result["pages"]
                                if p["mean_confidence"] is not None and p["mean_confidence"] < 0.6],
            "json": str(json_path), "txt": str(txt_path),
            "error": next((s["error_message"] for s in doc_summaries if s["error_message"]), None),
        })
        slug = doc_tasks[0]["slug"]
        manifest_by_slug.setdefault(slug, (doc_tasks[0]["ocr_dir"], []))[1].append(patch)

    for _slug, (ocr_dir, rows) in manifest_by_slug.items():
        mdir = Path(ocr_dir)
        mdir.mkdir(parents=True, exist_ok=True)
        with open(mdir / "ocr_manifest.jsonl", "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    wall = round(time.perf_counter() - started, 3)
    succeeded = [d for d in doc_results if d["status"] == common.STATUS_OCR_PARSED]
    failed = [d for d in doc_results if d["status"] != common.STATUS_OCR_PARSED]
    report = {
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "parameters": {
            "workers": args.workers, "group_size": args.group_size, "dpi": args.dpi,
            "engine": "RapidOCR/onnxruntime", "start_method": "spawn",
            "session_threads": next((g["session_threads"] for g in summaries
                                      if g.get("session_threads")), None),
            "worker_cpu_mean": round(statistics.fmean(
                g["worker_cpu_mean"] for g in summaries if g.get("worker_cpu_mean")), 1),
            "worker_cpu_max": max(
                g["worker_cpu_max"] for g in summaries if g.get("worker_cpu_max") is not None),
            "force": args.force,
        },
        "wall_seconds": wall,
        "memory_peak_mb": monitor.peak_mb,
        "counts": {
            "planned_docs": len(by_doc), "planned_groups": len(tasks),
            "succeeded_docs": len(succeeded), "failed_docs": len(failed),
            "total_pages": sum(d["page_count"] for d in doc_results),
            "total_chars": sum(d["text_char_count"] for d in doc_results),
            "total_blocks": sum(d["block_count"] for d in doc_results),
            "total_tables": sum(d["table_count"] for d in doc_results),
            "total_amounts": sum(d["amount_count"] for d in doc_results),
            "total_numbers": sum(d["numeric_count"] for d in doc_results),
        },
        "docs": sorted(doc_results, key=lambda d: (d["company_code"], d["doc_id"])),
        "groups": sorted(summaries, key=lambda s: s["task_id"]),
    }

    report_path = common.OCR_ROOT / "outputs" / "parallel_ocr_report.json"
    common.write_json(report_path, report)
    print(json.dumps({"wall_seconds": wall, "memory_peak_mb": monitor.peak_mb,
                      "succeeded": len(succeeded), "failed": len(failed),
                      "groups": len(summaries)}, ensure_ascii=False, indent=2))
    print(f"报告: {report_path}")


if __name__ == "__main__":
    main()
