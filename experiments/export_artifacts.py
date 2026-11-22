"""LLM 实验产物导出：论断汇总、得分、收敛长表 CSV + 收敛曲线 SVG。

输出目录 outputs/llm_run/：
    llm_claims_summary.csv   全部公司的论断汇总（含自然语言句子与来源）
    llm_scores.csv           每条论断 S/R/I/phi0/phi_inf/达标/缺陷/修正轮
    llm_convergence.csv      长表：company, claim_id, round, phi
    convergence_curve_{code}.svg  每公司可信度收敛曲线
    convergence_index.html   汇总全部 SVG，便于一次查看
"""

from __future__ import annotations

import csv
from pathlib import Path

from core.svg_chart import line_chart

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = PROJECT_ROOT / "outputs" / "llm_run"


def _write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def _defect_map(snapshot: dict) -> dict[int, dict]:
    """从修正轮次重建初始论断的缺陷与处置。"""
    out: dict[int, dict] = {}
    for rr in snapshot["revision"]["rounds"]:
        for item in rr.get("items", []):
            cid = item["claim_id"]
            out.setdefault(cid, {"defect": item["defect"],
                                 "rho": rr["rho"],
                                 "fixed": item["selected_id"] is not None})
    return out


def export_company_tables(snapshots: dict, out_dir: Path) -> None:
    summary_rows, score_rows = [], []
    for code, snap in snapshots.items():
        company = snap["company"]
        defects = _defect_map(snap)
        final_phi = snap["iteration"]["rounds"][-1]["phi"]
        theta = snap["config"]["theta"]

        for c in snap["claims"]:
            cid = c["id"]
            summary_rows.append([
                company["code"], company["name"], cid, c["role"], c["backend"],
                c["type"], c["topic"], c["polarity"], len(c["premises"]),
                "|".join(c["sources"]), "|".join(c["methods"]),
                c["sentence"]])
            phi_inf = final_phi.get(str(cid), c["phi0"])
            disp = defects.get(cid, {})
            score_rows.append([
                company["code"], cid, c["role"], c["backend"],
                c["S"], c["R"], c["I"], c["phi0"], phi_inf,
                int(phi_inf >= theta), disp.get("defect", ""),
                disp.get("rho", 0)])

    _write_csv(out_dir / "llm_claims_summary.csv",
               ["company_code", "company_name", "claim_id", "role", "backend",
                "claim_type", "topic", "polarity", "n_premises", "sources",
                "methods", "sentence"], summary_rows)
    _write_csv(out_dir / "llm_scores.csv",
               ["company_code", "claim_id", "role", "backend", "S", "R", "I",
                "phi0", "phi_inf", "passed", "defect", "revision_round"],
               score_rows)


def export_convergence_csv(snapshots: dict, out_dir: Path) -> None:
    rows = []
    for code, snap in snapshots.items():
        for rr in snap["iteration"]["rounds"]:
            rnd = rr["round"]
            for cid, phi in rr["phi"].items():
                rows.append([code, cid, rnd, phi])
    _write_csv(out_dir / "llm_convergence.csv",
               ["company_code", "claim_id", "round", "phi"], rows)


def export_pass_rate_csv(snapshots: dict, out_dir: Path) -> None:
    """系统级可采用率演进长表 + 系统收敛汇总（对应新收敛判据）。"""
    rate_rows, conv_rows = [], []
    for code, snap in snapshots.items():
        rv = snap["revision"]
        target = snap["config"]["pass_rate_target"]
        for h in rv["pass_rate_history"]:
            rate_rows.append([code, h["rho"], h["pass_rate"],
                              h["n_passed"], h["n_total"]])
        n_rev = len([r for r in rv["rounds"] if r.get("action") == "replaced"])
        conv_rows.append([
            code, snap["company"]["name"],
            rv["pass_rate_history"][-1]["n_total"],
            rv["pass_rate_history"][-1]["n_passed"],
            rv["final_pass_rate"], target,
            int(rv["system_converged"]), rv["stop_reason"], n_rev])
    _write_csv(out_dir / "llm_pass_rate.csv",
               ["company_code", "rho", "pass_rate", "n_passed", "n_total"],
               rate_rows)
    _write_csv(out_dir / "llm_system_convergence.csv",
               ["company_code", "company_name", "n_total", "n_passed",
                "final_pass_rate", "pass_rate_target", "system_converged",
                "stop_reason", "n_replaced_rounds"], conv_rows)


def export_convergence_svg(snapshots: dict, out_dir: Path) -> list[Path]:
    paths = []
    for code, snap in snapshots.items():
        rounds = snap["iteration"]["rounds"]
        x_labels = [str(r["round"]) for r in rounds]
        # 以初始论断 id 为序列，逐轮取 φ；缺失（被替换后）自然为 None。
        claim_ids = [c["id"] for c in snap["claims"]]
        role_by_id = {c["id"]: c["role"] for c in snap["claims"]}
        series = {}
        for cid in claim_ids:
            key = f"#{cid} {role_by_id[cid]}"
            series[key] = [r["phi"].get(str(cid)) for r in rounds]
        svg = line_chart(
            series, x_labels,
            f"可信度收敛曲线 · {snap['company']['name']}（{code}）",
            y_min=0.0, y_max=1.0)
        path = out_dir / f"convergence_curve_{code}.svg"
        path.write_text(svg, encoding="utf-8")
        paths.append(path)
    return paths


def export_index(svg_paths: list[Path], snapshots: dict, out_dir: Path) -> Path:
    blocks = []
    for p in svg_paths:
        code = p.stem.replace("convergence_curve_", "")
        name = snapshots[code]["company"]["name"]
        blocks.append(f"<h2>{name}（{code}）</h2>" + p.read_text(encoding="utf-8"))
    html = ("<!doctype html><html lang='zh'><head><meta charset='utf-8'>"
            "<title>收敛曲线汇总</title></head><body style='margin:24px;font-family:"
            "Microsoft YaHei,sans-serif'>" + "".join(blocks) + "</body></html>")
    path = out_dir / "convergence_index.html"
    path.write_text(html, encoding="utf-8")
    return path


def export_all(snapshots: dict, out_dir: Path | None = None) -> Path:
    out = out_dir or OUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    export_company_tables(snapshots, out)
    export_convergence_csv(snapshots, out)
    export_pass_rate_csv(snapshots, out)
    svg_paths = export_convergence_svg(snapshots, out)
    export_index(svg_paths, snapshots, out)
    return out
