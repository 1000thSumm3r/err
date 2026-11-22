"""事件类清洗：公告清单、新闻元数据。

这两类表没有“分析 + 元数据”边界，字段本身均为有用信息，因此不做
列剥离，只做日期标准化与字段重命名。输出到 processed/events/<公司slug>/。
"""

from __future__ import annotations

from .io_utils import read_csv_rows, to_float, write_csv, normalize_date
from .paths import CompanyDir, Paths


def _announcements(raw_rows: list[dict]) -> list[dict]:
    out = []
    for raw in raw_rows:
        d = normalize_date(raw.get("公告日期"))
        if d is None:
            continue
        out.append({
            "company_code": raw.get("公司代码"),
            "announce_date": d,
            "title": raw.get("公告名称"),
            "summary": raw.get("要点"),
            "url": raw.get("链接"),
            "announcement_id": raw.get("公告ID"),
            "local_pdf": raw.get("本地原文"),
            "sha256": raw.get("sha256"),
            "pdf_pages": to_float(raw.get("PDF页数")),
        })
    return out


def _news(raw_rows: list[dict]) -> list[dict]:
    out = []
    for raw in raw_rows:
        raw_dt = raw.get("发布时间（北京时间）")
        d = normalize_date(raw_dt)
        if d is None:
            continue
        out.append({
            "company_code": raw.get("公司代码"),
            "title": raw.get("标题"),
            "media": raw.get("媒体"),
            "publish_date": d,
            "publish_time_raw": raw_dt,
            "url": raw.get("链接"),
            "summary": raw.get("一句话摘要"),
        })
    return out


def run(paths: Paths, company: CompanyDir) -> list[str]:
    out_dir = paths.ensure_out("events", company)
    written: list[str] = []

    ann = company.path / "公告清单_20261030.csv"
    if ann.exists():
        rows = _announcements(read_csv_rows(ann))
        if rows:
            p = out_dir / "announcements.csv"
            write_csv(p, rows, list(rows[0].keys()))
            written.append(str(p))

    news = company.path / "新闻元数据_财联社.csv"
    if news.exists():
        rows = _news(read_csv_rows(news))
        if rows:
            p = out_dir / "news.csv"
            write_csv(p, rows, list(rows[0].keys()))
            written.append(str(p))
    return written
