"""OCR 子项目共享引导：路径、状态常量、清单读取。

设计约束（与 pipeline/README.md 对齐）
    * 原始数据根（D 盘）只读：本模块及上层脚本绝不修改/删除/移动原始 PDF。
    * 所有派生产物只写项目根内：processed/ 或 ocr_image_pdf/outputs/。
    * 复用 pipeline 的 paths / io_utils，保持公司目录、日期、JSONL 命名约定一致。
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Optional

# ---- 路径解析 ------------------------------------------------------------
OCR_ROOT = Path(__file__).resolve().parent.parent          # ocr_image_pdf/
PROJECT_ROOT = OCR_ROOT.parent                              # argmin_research_project/
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.io_utils import normalize_date, read_csv_rows  # noqa: E402
from pipeline.paths import CompanyDir, Paths                 # noqa: E402

# ---- parse_status 取值（既有 + OCR 新增） ----------------------------------
# 既有：parsed / parsed_template / metadata_only /
#        skipped_unrecognized_name / skipped_not_in_index
# OCR 新增（只作用于派生清单，不改原始文件）：
STATUS_IMAGE_ONLY = "image_only"          # 已确认无文本层，OCR 尚未成功
STATUS_NEEDS_OCR = "needs_ocr"            # 无文本层且建议优先 OCR（高价值/曾误标 parsed）
STATUS_OCR_PARSED = "ocr_parsed"          # OCR 成功并产出可用文本
STATUS_OCR_FAILED = "ocr_failed"           # 尝试 OCR 但无可信文本
STATUS_OCR_SKIPPED = "ocr_skipped"        # 明确不 OCR，仅保留清单元数据

# 结构化结果 schema 版本，写入每个 OCR JSON 顶层。
SCHEMA_VERSION = "1.0"


def get_paths(raw_root: Optional[str] = None,
              out_root: Optional[str] = None) -> Paths:
    """构造 Paths；允许参数覆盖，缺省走 pipeline 默认值/环境变量。"""
    return Paths(raw_root=raw_root, out_root=out_root)


def processed_pdf_dir(paths: Paths, company: CompanyDir) -> Path:
    """现有事实证据目录：processed/pdf/<slug>/。"""
    return paths.out_dir("pdf", company)


def processed_ocr_dir(paths: Paths, company: CompanyDir) -> Path:
    """OCR 派生目录：processed/ocr/<slug>/（新建，不覆盖既有 processed/pdf）。"""
    return paths.out_dir("ocr", company)


def load_announcement_csv(paths: Paths, company: CompanyDir) -> dict[str, dict]:
    """读公告清单 CSV，按 PDF 文件 stem 建索引，保留 OCR 关联所需全字段。

    返回: {doc_id(stem): {announcement_id, announce_date, title, gist, url,
                          sha256, declared_pages, local_rel, company_code}}
    与 clean_pdf._load_announcement_index 的关联键一致：PDF 文件名 stem。
    """
    csv_path = company.path / "公告清单_20261030.csv"
    if not csv_path.exists():
        return {}
    out: dict[str, dict] = {}
    for r in read_csv_rows(csv_path):
        local = (r.get("本地原文") or "").strip()
        if not local:
            continue
        stem = Path(local).stem
        out[stem] = {
            "announcement_id": (r.get("公告ID") or "").strip() or None,
            "announce_date": normalize_date(r.get("公告日期")),
            "title": (r.get("公告名称") or "").strip() or None,
            "gist": (r.get("要点") or "").strip() or None,
            "url": (r.get("链接") or "").strip() or None,
            "sha256": (r.get("sha256") or "").strip() or None,
            "declared_pages": _to_int(r.get("PDF页数")),
            "local_rel": local.replace("\\", "/"),
            "company_code": (r.get("公司代码") or "").strip() or None,
        }
    return out


def load_manifest(manifest_path: Path) -> dict[str, dict]:
    """读既有 pdf_manifest.jsonl，按 doc_id 建索引；文件缺失返回空表。"""
    if not manifest_path.exists():
        return {}
    out: dict[str, dict] = {}
    with open(manifest_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            out[row.get("doc_id", "")] = row
    return out


def _to_int(v: object) -> Optional[int]:
    try:
        return int(str(v).strip()) if v not in (None, "") else None
    except (ValueError, TypeError):
        return None


def write_json(path: Path, obj: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return path
