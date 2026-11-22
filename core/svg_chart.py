"""纯标准库手写 SVG 折线图（无 matplotlib 依赖）。

提供多序列折线图，用于可信度收敛曲线等；白底、简约，支持固定 y 域、
缺失值断线、右侧图例与每点 <title> 悬停提示。
"""

from __future__ import annotations

from html import escape
from typing import Sequence

# 区分度高的配色（避免大面积紫/靛蓝）。
PALETTE = ["#1f6feb", "#d97706", "#15803d", "#dc2626", "#0891b2",
           "#7c5a12", "#c2410c", "#0f766e", "#be185d", "#525252",
           "#4d7c0f", "#a16207"]


def _scale(value, lo, hi, out_lo, out_hi):
    if hi == lo:
        return out_lo
    return out_lo + (value - lo) * (out_hi - out_lo) / (hi - lo)


def line_chart(series: dict[str, Sequence[float]],
               x_labels: Sequence[str],
               title: str = "",
               y_min: float = 0.0,
               y_max: float = 1.0,
               width: int = 860,
               height: int = 440,
               y_ticks: int = 5) -> str:
    """生成自包含 SVG 字符串。

    series: {序列名: 与 x_labels 等长的数值列表，None 表示断点}
    """
    m_left, m_right, m_top, m_bottom = 58, 170, 46, 52
    plot_w = width - m_left - m_right
    plot_h = height - m_top - m_bottom
    n = len(x_labels)

    def x_px(i):
        if n <= 1:
            return m_left
        return m_left + plot_w * i / (n - 1)

    def y_px(v):
        return m_top + _scale(v, y_min, y_max, plot_h, 0.0)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Segoe UI, Microsoft YaHei, sans-serif">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
    ]
    if title:
        parts.append(f'<text x="{m_left}" y="26" font-size="17" font-weight="600" '
                     f'fill="#111827">{escape(title)}</text>')

    # 横向网格 + y 刻度
    for k in range(y_ticks + 1):
        val = y_min + (y_max - y_min) * k / y_ticks
        py = y_px(val)
        parts.append(f'<line x1="{m_left}" y1="{py:.1f}" x2="{m_left + plot_w}" '
                     f'y2="{py:.1f}" stroke="#e5e7eb" stroke-width="1"/>')
        parts.append(f'<text x="{m_left - 8}" y="{py + 4:.1f}" font-size="11" '
                     f'fill="#6b7280" text-anchor="end">{val:.2f}</text>')

    # x 轴标签（点过多则稀疏显示）
    step = max(1, n // 12)
    for i, label in enumerate(x_labels):
        if i % step == 0 or i == n - 1:
            px = x_px(i)
            parts.append(f'<text x="{px:.1f}" y="{m_top + plot_h + 20}" font-size="11" '
                         f'fill="#6b7280" text-anchor="middle">{escape(str(label))}</text>')

    # 轴线
    parts.append(f'<line x1="{m_left}" y1="{m_top}" x2="{m_left}" '
                 f'y2="{m_top + plot_h}" stroke="#9ca3af"/>')
    parts.append(f'<line x1="{m_left}" y1="{m_top + plot_h}" x2="{m_left + plot_w}" '
                 f'y2="{m_top + plot_h}" stroke="#9ca3af"/>')

    # 折线（处理 None 断线）
    for idx, (name, values) in enumerate(series.items()):
        color = PALETTE[idx % len(PALETTE)]
        seg: list[str] = []
        for i, v in enumerate(values):
            if v is None:
                continue
            px, py = x_px(i), y_px(v)
            cmd = "M" if not seg or values[i - 1] is None else "L"
            seg.append(f"{cmd}{px:.1f} {py:.1f}")
        if seg:
            parts.append(f'<path d="{" ".join(seg)}" fill="none" stroke="{color}" '
                         f'stroke-width="2" stroke-linejoin="round"/>')
        for i, v in enumerate(values):
            if v is None:
                continue
            px, py = x_px(i), y_px(v)
            parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3" fill="{color}">'
                         f'<title>{escape(name)} @ {escape(str(x_labels[i]))}: {v:.4f}'
                         f'</title></circle>')

    # 图例
    ly = m_top + 4
    for idx, name in enumerate(series):
        color = PALETTE[idx % len(PALETTE)]
        py = ly + idx * 20
        parts.append(f'<rect x="{m_left + plot_w + 16}" y="{py - 9}" width="14" '
                     f'height="14" rx="2" fill="{color}"/>')
        parts.append(f'<text x="{m_left + plot_w + 36}" y="{py + 2}" font-size="12" '
                     f'fill="#374151">{escape(name)}</text>')

    parts.append("</svg>")
    return "".join(parts)
