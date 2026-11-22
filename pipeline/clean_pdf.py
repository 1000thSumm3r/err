"""PDF 清洗：原始财报、原始公告、券商研报三类差异化处理。

定位
    * 原始财报：按"第X节"章节切分，只取结构化表 / MD&A 之外的增量
      （附注、会计政策、风险因素、重要事项），作为事实证据。
    * 原始公告：默认不解析正文（清单"要点"已覆盖），仅对高价值事件类型
      按需解析；PDF 作为可溯源底库。
    * 券商研报：定位为"写作模板"而非事实源，物理隔离到独立 domain，
      全部 chunk 标记 is_evidence=False，禁止进入事实证据包。

输出
    processed/pdf/<slug>/            财报 + 高价值公告（事实证据）
        docs/<doc_id>.txt
        pdf_chunk_index.jsonl
        pdf_manifest.jsonl
    processed/pdf_template/<slug>/   券商研报（非证据）
        docs/<doc_id>.txt
        report_outline.jsonl
        template_chunk_index.jsonl
        template_manifest.jsonl
"""

from __future__ import annotations

from pathlib import Path

from .io_utils import normalize_date, read_csv_rows, write_jsonl
from .paths import CompanyDir, Paths
from .pdf_utils import (RE_CN_NUM, RE_SECTION, broker_from_name, chunk_text,
                        extract_pages, open_pdf, parse_fin_filename,
                        parse_report_date, split_sections)

# 公告中需要解析正文的高价值事件关键词（报告类已由"原始财报"处理，此处不重复）。
HIGH_VALUE_KW: tuple[str, ...] = (
    "回购", "非公开发行", "定向增发", "定增", "业绩预告", "业绩快报",
    "利润分配", "分红", "股权激励", "限制性股票", "重大合同", "重大投资",
    "重组", "减持", "增持", "可转债", "募集资金",
)

# 财报期间类型 -> 公告清单标题匹配关键词（用于反查披露日，防前视）。
REPORT_TITLE_KW: dict[str, tuple[str, ...]] = {
    "annual": ("年度报告",),
    "semi": ("半年度报告", "半年报"),
    "q1": ("第一季度报告", "一季度报告", "一季报"),
    "q3": ("第三季度报告", "三季度报告", "三季报"),
}


# ============================================================ 公告清单映射
def _load_announcement_index(company: CompanyDir) -> dict[str, dict]:
    """读公告清单，建立 PDF 文件名 stem -> {日期, 标题, 要点, 链接}。"""
    f = company.path / "公告清单_20261030.csv"
    if not f.exists():
        return {}
    idx: dict[str, dict] = {}
    for r in read_csv_rows(f):
        stem = Path(r.get("本地原文", "")).stem
        if not stem:
            continue
        idx[stem] = {
            "announce_date": normalize_date(r.get("公告日期")),
            "title": r.get("公告名称"),
            "gist": r.get("要点"),
            "url": r.get("链接"),
            "announcement_id": r.get("公告ID"),
        }
    return idx


def _match_fin_announce(index: dict[str, dict], year: int,
                        kind: str) -> str | None:
    """按期间类型与年份在公告清单反查财报披露日；查不到返回 None。"""
    kws = REPORT_TITLE_KW.get(kind, ())
    hit = [
        v for v in index.values()
        if v.get("title") and str(year) in v["title"]
        and any(k in v["title"] for k in kws)
    ]
    if not hit:
        return None
    return sorted(v["announce_date"] or "" for v in hit)[0] or None


# ============================================================ 通用写出
def _write_full_text(out_dir: Path, doc_id: str, full_text: str) -> Path:
    docs = out_dir / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    p = docs / f"{doc_id}.txt"
    p.write_text(full_text, encoding="utf-8")
    return p


# ============================================================ 原始财报
def _process_financial(company: CompanyDir, pdf_path: Path,
                       index: dict[str, dict], out_dir: Path
                       ) -> tuple[list[dict], dict]:
    doc_id = pdf_path.stem
    fin = parse_fin_filename(doc_id)
    if fin is None:  # 文件名不符合财报命名，跳过并在 manifest 标注
        return [], {"doc_id": doc_id, "doc_type": "financial_report",
                    "parse_status": "skipped_unrecognized_name"}

    period_end = fin["period_end"]
    announce = _match_fin_announce(index, fin["year"], fin["period_kind"])
    # 防前视：披露日缺失时，保守地用报告期末作为可见时间上界并标注。
    effective_date = announce or period_end
    date_estimated = announce is None

    doc = open_pdf(pdf_path)
    try:
        pages = extract_pages(doc)
        full_text = "\n".join(p["text"] for p in pages)
        _write_full_text(out_dir, doc_id, full_text)

        sections = split_sections(pages, level=1)
        if len(sections) <= 1:  # 季报等结构简单，退化为"一、"二级切分
            sections = split_sections(pages, level=2)

        chunks: list[dict] = []
        for sec in sections:
            for j, piece in enumerate(chunk_text(sec["text"])):
                chunks.append({
                    "chunk_id": f"{doc_id}-c{len(chunks):03d}",
                    "company_code": company.code,
                    "doc_type": "financial_report",
                    "period_kind": fin["period_kind"],
                    "doc_id": doc_id,
                    "section": sec["section"],
                    "chunk_seq_in_section": j,
                    "start_page": sec["start_page"],
                    "period_end": period_end,
                    "announce_date": effective_date,
                    "date_estimated": date_estimated,
                    "is_evidence": True,
                    "char_count": len(piece),
                    "text": piece,
                })
    finally:
        doc.close()

    manifest = {
        "doc_id": doc_id,
        "doc_type": "financial_report",
        "period_kind": fin["period_kind"],
        "period_end": period_end,
        "announce_date": effective_date,
        "date_estimated": date_estimated,
        "parse_status": "parsed",
        "chunk_count": len(chunks),
        "source_file": f"原始财报/{pdf_path.name}",
    }
    return chunks, manifest


# ============================================================ 原始公告
def _process_announcement(company: CompanyDir, pdf_path: Path,
                          info: dict | None, out_dir: Path
                          ) -> tuple[list[dict], dict]:
    doc_id = pdf_path.stem
    base = {
        "doc_id": doc_id,
        "doc_type": "announcement",
        "source_file": f"原始公告/{pdf_path.name}",
    }

    if info is None:  # 清单未收录：无日期/标题，无法防前视，保守不解析
        return [], {**base, "parse_status": "skipped_not_in_index",
                    "chunk_count": 0}

    title = info.get("title") or ""
    if not any(k in title for k in HIGH_VALUE_KW):
        # 非高价值：以清单"要点"为准，不解析正文
        return [], {**base, "parse_status": "metadata_only",
                    "announce_date": info.get("announce_date"),
                    "title": title, "gist": info.get("gist"),
                    "chunk_count": 0}

    doc = open_pdf(pdf_path)
    try:
        pages = extract_pages(doc)
        full_text = "\n".join(p["text"] for p in pages)
        _write_full_text(out_dir, doc_id, full_text)

        sections = split_sections(pages, level=2)
        if len(sections) <= 1:
            sections = [{"section": "全文", "start_page": 1, "text": full_text}]

        chunks: list[dict] = []
        for sec in sections:
            for j, piece in enumerate(chunk_text(sec["text"])):
                chunks.append({
                    "chunk_id": f"{doc_id}-c{len(chunks):03d}",
                    "company_code": company.code,
                    "doc_type": "announcement",
                    "doc_id": doc_id,
                    "section": sec["section"],
                    "chunk_seq_in_section": j,
                    "start_page": sec["start_page"],
                    "announce_date": info.get("announce_date"),
                    "title": title,
                    "date_estimated": False,
                    "is_evidence": True,
                    "char_count": len(piece),
                    "text": piece,
                })
    finally:
        doc.close()

    manifest = {**base, "parse_status": "parsed",
                "announce_date": info.get("announce_date"),
                "title": title, "gist": info.get("gist"),
                "chunk_count": len(chunks)}
    return chunks, manifest


# ============================================================ 券商研报（非证据）
def _process_broker_report(company: CompanyDir, pdf_path: Path,
                           out_dir: Path) -> tuple[list[dict], list[dict], dict]:
    doc_id = pdf_path.stem
    pub_date = parse_report_date(doc_id)
    broker = broker_from_name(doc_id)

    doc = open_pdf(pdf_path)
    try:
        pages = extract_pages(doc)
        full_text = "\n".join(p["text"] for p in pages)
        _write_full_text(out_dir, doc_id, full_text)

        # 标题骨架：收集"第X节"与"一、"两类标题，供写作结构参考
        outline: list[dict] = []
        for p in pages:
            for line in p["text"].split("\n"):
                if RE_SECTION.match(line) or (
                    RE_CN_NUM.match(line) and len(line) <= 40
                ):
                    outline.append({"doc_id": doc_id,
                                    "page_no": p["page_no"], "heading": line})

        sections = split_sections(pages, level=1)
        if len(sections) <= 1:
            sections = split_sections(pages, level=2)
        if len(sections) <= 1:
            sections = [{"section": "全文", "start_page": 1, "text": full_text}]

        chunks: list[dict] = []
        for sec in sections:
            for j, piece in enumerate(chunk_text(sec["text"])):
                chunks.append({
                    "chunk_id": f"{doc_id}-t{len(chunks):03d}",
                    "company_code": company.code,
                    "doc_type": "broker_report",
                    "doc_id": doc_id,
                    "broker": broker,
                    "section": sec["section"],
                    "chunk_seq_in_section": j,
                    "start_page": sec["start_page"],
                    "publish_date": pub_date,
                    # 硬标记：研报内容一律不得作为事实证据
                    "is_evidence": False,
                    "usage": "writing_template_only",
                    "char_count": len(piece),
                    "text": piece,
                })
    finally:
        doc.close()

    manifest = {"doc_id": doc_id, "doc_type": "broker_report",
                "broker": broker, "publish_date": pub_date,
                "parse_status": "parsed_template",
                "chunk_count": len(chunks),
                "source_file": f"研报_模板/{pdf_path.name}"}
    return chunks, outline, manifest


# ============================================================ 编排入口
def run(paths: Paths, company: CompanyDir) -> list[str]:
    index = _load_announcement_index(company)
    evidence_dir = paths.ensure_out("pdf", company)
    template_dir = paths.ensure_out("pdf_template", company)

    ev_chunks: list[dict] = []
    ev_manifest: list[dict] = []
    tpl_chunks: list[dict] = []
    tpl_manifest: list[dict] = []
    tpl_outline: list[dict] = []
    written: list[str] = []

    # 1) 原始财报（事实证据）
    fin_dir = company.path / "原始财报"
    if fin_dir.exists():
        for pdf in sorted(fin_dir.glob("*.pdf")):
            chunks, man = _process_financial(company, pdf, index, evidence_dir)
            ev_chunks.extend(chunks)
            ev_manifest.append(man)

    # 2) 原始公告（高价值才解析为事实证据）
    ann_dir = company.path / "原始公告"
    if ann_dir.exists():
        for pdf in sorted(ann_dir.glob("*.pdf")):
            chunks, man = _process_announcement(
                company, pdf, index.get(pdf.stem), evidence_dir)
            ev_chunks.extend(chunks)
            ev_manifest.append(man)

    # 3) 券商研报（非证据，隔离）
    rpt_dir = company.path / "研报_模板"
    if rpt_dir.exists():
        for pdf in sorted(rpt_dir.glob("*.pdf")):
            chunks, outline, man = _process_broker_report(
                company, pdf, template_dir)
            tpl_chunks.extend(chunks)
            tpl_outline.extend(outline)
            tpl_manifest.append(man)

    if ev_chunks:
        p = evidence_dir / "pdf_chunk_index.jsonl"
        write_jsonl(p, ev_chunks)
        written.append(str(p))
    if ev_manifest:
        p = evidence_dir / "pdf_manifest.jsonl"
        write_jsonl(p, ev_manifest)
        written.append(str(p))
    if tpl_chunks:
        p = template_dir / "template_chunk_index.jsonl"
        write_jsonl(p, tpl_chunks)
        written.append(str(p))
    if tpl_outline:
        p = template_dir / "report_outline.jsonl"
        write_jsonl(p, tpl_outline)
        written.append(str(p))
    if tpl_manifest:
        p = template_dir / "template_manifest.jsonl"
        write_jsonl(p, tpl_manifest)
        written.append(str(p))
    return written
