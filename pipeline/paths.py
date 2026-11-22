"""路径解析：原始数据根、清洗输出根、公司目录发现。

设计约束
    * 清洗层只读原始数据、只写 processed/，绝不修改或移动原始文件。
    * 两个根目录均可由环境变量覆盖，默认值与 core/local_data.py 对齐。
    * 本模块不依赖 core，pipeline 可独立运行 / 移植。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# 项目根目录（本文件位于 <root>/pipeline/paths.py）。
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 原始数据根：默认本机真实数据目录，允许 ARGMIN_DATA_ROOT 覆盖。
DEFAULT_RAW_ROOT = Path(
    r"D:\微信\xwechat_files\wxid_qaahc80cehbz22_dbc5\msg\file"
    r"\2026-11\data\data"
)

# 清洗产物根：默认项目内 processed/，允许 ARGMIN_PROCESSED_ROOT 覆盖。
DEFAULT_OUT_ROOT = PROJECT_ROOT / "processed"


@dataclass(frozen=True)
class CompanyDir:
    """一家公司的物理目录与解析出的代码、名称。"""

    code: str
    name: str
    path: Path

    @property
    def slug(self) -> str:
        """目录名（代码_名称），用于在 processed 下保持同构。"""
        return f"{self.code}_{self.name}"


class Paths:
    """统一管理原始根、输出根与公司目录发现。"""

    def __init__(self, raw_root: str | Path | None = None,
                 out_root: str | Path | None = None) -> None:
        self.raw_root = Path(
            raw_root or os.environ.get("ARGMIN_DATA_ROOT") or DEFAULT_RAW_ROOT
        )
        self.out_root = Path(
            out_root or os.environ.get("ARGMIN_PROCESSED_ROOT") or DEFAULT_OUT_ROOT
        )
        if not self.raw_root.exists():
            raise FileNotFoundError(f"原始数据根不存在: {self.raw_root}")

    # ---------------------------------------------------------- 公司发现
    def companies(self) -> list[CompanyDir]:
        """发现命名为“代码_名称”的公司目录，按代码升序。"""
        out: list[CompanyDir] = []
        for p in self.raw_root.iterdir():
            if p.is_dir() and "_" in p.name:
                code, name = p.name.split("_", 1)
                if code.isdigit():
                    out.append(CompanyDir(code, name, p))
        return sorted(out, key=lambda c: c.code)

    # ---------------------------------------------------------- 原始路径
    def company_raw(self, code: str) -> CompanyDir:
        hit = next((c for c in self.companies() if c.code == code), None)
        if hit is None:
            raise KeyError(f"原始数据无公司目录: {code}")
        return hit

    # ---------------------------------------------------------- 输出路径
    def out_dir(self, domain: str, company: CompanyDir | None = None) -> Path:
        """输出子目录：processed/<domain>/[<公司slug>/]。

        公司级产物（行情/财务等）放在公司子目录下保持同构；
        全局产物（宏观/申万/大盘）直接放在 domain 目录下。
        """
        base = self.out_root / domain
        if company is not None:
            base = base / company.slug
        return base

    def ensure_out(self, domain: str, company: CompanyDir | None = None) -> Path:
        d = self.out_dir(domain, company)
        d.mkdir(parents=True, exist_ok=True)
        return d
