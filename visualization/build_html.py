"""构建分步可视化：生成五家快照并注入 HTML 模板，输出自包含单文件。

计算全部由经过验证的五模块 Python 完成；HTML 仅做分步展示，不重算数学。
用法：
    python -m visualization.build_html
"""

from __future__ import annotations

import json
from pathlib import Path

from visualization.snapshot import build_all_snapshots

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
TEMPLATE = HERE / "template.html"
OUTPUT = PROJECT / "outputs" / "step_by_step_visualization.html"
PLACEHOLDER = "/*__DATA__*/"


def build(data_root=None) -> Path:
    snapshots = build_all_snapshots(data_root=data_root)
    payload = json.dumps(snapshots, ensure_ascii=False, separators=(",", ":"))

    template = TEMPLATE.read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        raise RuntimeError("模板中未找到数据占位符")
    html = template.replace(PLACEHOLDER, payload, 1)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(html, encoding="utf-8")
    size_kb = OUTPUT.stat().st_size / 1024
    print(f"已生成：{OUTPUT}")
    print(f"公司数：{len(snapshots)}，文件大小：{size_kb:.1f} KB")
    return OUTPUT


if __name__ == "__main__":
    build()
