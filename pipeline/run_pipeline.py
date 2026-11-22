"""清洗管道编排入口。

把公司级步骤（对每家公司运行）与全局步骤（运行一次）统一编排，
支持 dry-run、按步骤/公司筛选。默认不执行任何写操作，需显式运行。

用法（在项目根目录）：
    python -m pipeline.run_pipeline --dry-run                 # 只预览计划
    python -m pipeline.run_pipeline                          # 执行全部
    python -m pipeline.run_pipeline --steps price,valuation  # 只跑指定步骤
    python -m pipeline.run_pipeline --companies 600519       # 只处理指定公司
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from . import (clean_benchmark, clean_corporate, clean_events,
               clean_financial, clean_industry, clean_macro,
               clean_pdf, clean_price, clean_text, clean_valuation,
               data_quality)
from .paths import Paths

# 公司级步骤：run(paths, company)；按数据处理顺序排列。
COMPANY_STEPS = {
    "price": clean_price,
    "valuation": clean_valuation,
    "financial": clean_financial,
    "corporate": clean_corporate,
    "events": clean_events,
    "text": clean_text,
    "pdf": clean_pdf,
}

# 全局步骤：run(paths)。
GLOBAL_STEPS = {
    "macro": clean_macro,
    "industry": clean_industry,
    "benchmark": clean_benchmark,
    "quality": data_quality,
}


@dataclass
class Result:
    step: str
    scope: str
    files: list[str]


def _parse_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [s.strip() for s in raw.split(",") if s.strip()]


def run_pipeline(paths: Paths, steps: list[str] | None,
                 companies: list[str] | None, dry_run: bool) -> list[Result]:
    all_companies = paths.companies()
    if companies:
        wanted = set(companies)
        all_companies = [c for c in all_companies if c.code in wanted]
        if not all_companies:
            raise SystemExit(f"未找到匹配公司: {companies}")

    company_steps = COMPANY_STEPS if not steps else {
        k: v for k, v in COMPANY_STEPS.items() if k in steps}
    global_steps = GLOBAL_STEPS if not steps else {
        k: v for k, v in GLOBAL_STEPS.items() if k in steps}

    results: list[Result] = []

    if dry_run:
        for name in company_steps:
            for c in all_companies:
                print(f"[dry-run] company-step={name:<9} target={c.slug}")
        for name in global_steps:
            print(f"[dry-run] global-step ={name}")
        return results

    for name, module in company_steps.items():
        for c in all_companies:
            files = module.run(paths, c)
            results.append(Result(name, c.slug, files))
            print(f"[ok] {name:<9} {c.slug}: {len(files)} 个文件")

    for name, module in global_steps.items():
        files = module.run(paths)
        results.append(Result(name, "global", files))
        print(f"[ok] {name:<9} global: {len(files)} 个文件")

    total = sum(len(r.files) for r in results)
    print(f"\n完成：{len(results)} 个步骤，共写出 {total} 个文件 -> {paths.out_root}")
    return results


def main() -> None:
    ap = argparse.ArgumentParser(description="原始数据清洗管道")
    ap.add_argument("--dry-run", action="store_true", help="只预览计划，不写文件")
    ap.add_argument("--steps", type=str, default=None,
                    help="逗号分隔的步骤名，默认全部")
    ap.add_argument("--companies", type=str, default=None,
                    help="逗号分隔的公司代码，默认全部")
    ap.add_argument("--raw-root", type=str, default=None)
    ap.add_argument("--out-root", type=str, default=None)
    args = ap.parse_args()

    paths = Paths(raw_root=args.raw_root, out_root=args.out_root)
    run_pipeline(paths, _parse_list(args.steps),
                 _parse_list(args.companies), args.dry_run)


if __name__ == "__main__":
    main()
