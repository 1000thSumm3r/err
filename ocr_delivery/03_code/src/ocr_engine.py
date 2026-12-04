"""OCR 后端抽象：默认 RapidOCR（onnxruntime 离线推理），兼容 1.x/2.x API。

后端选择与取舍见 docs/PLAN.md。本模块只负责：
    * 懒加载引擎（缺依赖时抛出带安装命令的 OcrUnavailable，不影响检测/ dry-run）；
    * 把不同版本返回值归一化为统一结构：
      [{"box": <四点多边形或 xyxy>, "text": str, "confidence": float}]
"""

from __future__ import annotations

import importlib.metadata
import sys
from pathlib import Path
from typing import Optional

if __package__:
    from . import structure
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import structure  # type: ignore


class OcrUnavailable(RuntimeError):
    """OCR 依赖未安装或初始化失败；携带可操作的安装/排查提示。"""


def _package_version(names: tuple[str, ...]) -> Optional[str]:
    for n in names:
        try:
            return importlib.metadata.version(n)
        except importlib.metadata.PackageNotFoundError:
            continue
    return None


def _to_list(obj):
    """把 numpy 数组 / 嵌套序列统一成 Python list。"""
    if obj is None:
        return None
    if hasattr(obj, "tolist"):
        return obj.tolist()
    return obj


class RapidOcrBackend:
    """RapidOCR 封装：自动探测 rapidocr 2.x 或 rapidocr-onnxruntime 1.x。"""

    def __init__(self) -> None:
        self._engine = None
        self.flavor: Optional[str] = None
        self.package_name: Optional[str] = None
        self._init_engine()

    def _init_engine(self) -> None:
        try:  # RapidOCR 2.x（PyPI: rapidocr）
            from rapidocr import RapidOCR  # type: ignore

            self._engine = RapidOCR()
            self.flavor = "rapidocr_2x"
            self.package_name = "rapidocr"
            return
        except ImportError:
            pass
        try:  # RapidOCR 1.x（PyPI: rapidocr-onnxruntime）
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            self._engine = RapidOCR()
            self.flavor = "rapidocr_1x"
            self.package_name = "rapidocr-onnxruntime"
            return
        except ImportError as exc:
            raise OcrUnavailable(
                "未安装 OCR 后端。离线推荐：pip install rapidocr-onnxruntime\n"
                "或新版：pip install rapidocr onnxruntime\n"
                "当前 Python: " + sys.version.split()[0]
            ) from exc

    def engine_info(self) -> dict:
        info = {
            "engine": "RapidOCR",
            "flavor": self.flavor,
            "package": self.package_name,
            "package_version": _package_version(
                ("rapidocr", "rapidocr-onnxruntime", "rapidocr_onnxruntime")
            ),
            "runtime": "onnxruntime",
            "runtime_version": _package_version(("onnxruntime",)),
            "language": "chinese+english（PP-OCR 默认中英混合模型）",
            "offline": True,
        }
        try:
            import onnxruntime as ort

            info["providers"] = ort.get_available_providers()
        except ImportError:
            info["providers"] = None
        return info

    def ocr(self, image_bgr) -> list[dict]:
        """对 BGR ndarray 做 OCR，返回归一化框列表。"""
        res = self._engine(image_bgr)
        return self._normalize(res)

    @staticmethod
    def _normalize(res) -> list[dict]:
        # 1.x 返回 (result, elapse)；result 为 [[box, text, score], ...] 或 None
        if isinstance(res, tuple) and res:
            result = res[0]
        elif hasattr(res, "txts"):  # 2.x RapidOCROutput
            txts = _to_list(res.txts) or []
            scores = _to_list(res.scores) or []
            boxes = _to_list(res.boxes) or []
            result = [[boxes[i], txts[i], scores[i]] for i in range(len(txts))]
        else:
            result = res

        out: list[dict] = []
        if not result:
            return out
        for row in result:
            if not row or len(row) < 2:
                continue
            box, text, score = row[0], row[1], row[2] if len(row) > 2 else 1.0
            try:
                conf = float(score)
            except (TypeError, ValueError):
                conf = 1.0
            out.append({
                "box": _to_list(box),
                "text": str(text),
                "confidence": conf,
            })
        return out


def get_engine(backend: str = "rapidocr") -> RapidOcrBackend:
    """工厂入口；当前仅实现 rapidocr，预留 backend 扩展位。"""
    if backend.lower() != "rapidocr":
        raise OcrUnavailable(f"暂未实现后端: {backend}（可选 rapidocr）")
    return RapidOcrBackend()
