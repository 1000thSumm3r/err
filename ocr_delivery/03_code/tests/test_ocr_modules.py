"""无 OCR 引擎依赖的单元测试：金额抽取、行聚类、表格启发式、schema 结构自检。

运行（项目根目录）：
    python -m unittest ocr_image_pdf.tests.test_ocr_modules -v
或直接：
    python ocr_image_pdf/tests/test_ocr_modules.py
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

import structure  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "schema" / "ocr_result.schema.json"


def _block(text: str, bbox: list[float], conf: float = 0.95) -> dict:
    return {"block_id": "b0", "page_no": 1, "bbox": bbox, "confidence": conf,
            "text": text, "reading_order": 0, "block_type": "text"}


class TestAmounts(unittest.TestCase):
    def test_money_cny_yi(self):
        blocks = [_block("营业收入 1,234.56 亿元", [0, 0, 200, 20])]
        amounts = structure.extract_amounts(blocks, 1)
        self.assertEqual(len(amounts), 1)
        a = amounts[0]
        self.assertAlmostEqual(a["number"], 1234.56)
        self.assertEqual(a["unit"], "亿元")
        self.assertAlmostEqual(a["normalized_amount"], 1234.56 * 1e8)
        self.assertIsNone(a["currency"])

    def test_percent_not_money(self):
        blocks = [_block("毛利率 12.34%", [0, 0, 200, 20])]
        amounts = structure.extract_amounts(blocks, 1)
        self.assertEqual(len(amounts), 1)
        self.assertEqual(amounts[0]["unit"], "%")
        self.assertIsNone(amounts[0]["normalized_amount"])

    def test_year_excluded(self):
        blocks = [_block("2025 年年度报告", [0, 0, 200, 20])]
        self.assertEqual(structure.extract_amounts(blocks, 1), [])


class TestRowsAndTables(unittest.TestCase):
    def test_reading_order_rows(self):
        boxes = [
            {"box": [140, 10, 200, 30], "text": "第一行右", "confidence": 0.9},
            {"box": [10, 50, 120, 70], "text": "第二行", "confidence": 0.9},
            {"box": [10, 10, 120, 30], "text": "第一行左", "confidence": 0.9},
        ]
        boxes = [{**b, "bbox": structure.bbox_from_box(b["box"])} for b in boxes]
        blocks = structure.to_blocks(boxes, 1)
        ordered = [b["text"] for b in sorted(blocks, key=lambda x: x["reading_order"])]
        self.assertEqual(ordered[0], "第一行左")
        self.assertEqual(ordered[1], "第一行右")
        self.assertEqual(ordered[2], "第二行")

    def test_table_heuristic(self):
        rows_input = [
            [_block("项目", [0, 0, 80, 20]), _block("金额", [100, 0, 180, 20])],
            [_block("净利润", [0, 40, 80, 60]), _block("88.88 亿元", [100, 40, 180, 60])],
        ]
        blocks = [b for row in rows_input for b in row]
        tables = structure.extract_tables(blocks, 1)
        self.assertEqual(len(tables), 1)
        t = tables[0]
        self.assertEqual(t["n_rows"], 2)
        self.assertEqual(t["n_cols"], 2)
        self.assertEqual(t["rows"][0][0]["text"], "项目")
        self.assertEqual(t["rows"][1][1]["text"], "88.88 亿元")


class TestNumbers(unittest.TestCase):
    def test_percent_and_number(self):
        blocks = [_block("资产负债率 62.35%，营收 1,234.56 亿元", [0, 0, 240, 20])]
        nums = structure.extract_numbers(blocks, 1)
        kinds = {n["kind"] for n in nums}
        self.assertIn("percent", kinds)
        self.assertIn("number", kinds)
        pct = next(n for n in nums if n["kind"] == "percent")
        self.assertAlmostEqual(pct["number"], 62.35)

    def test_year_excluded(self):
        blocks = [_block("2025年年度报告", [0, 0, 200, 20])]
        self.assertEqual(structure.extract_numbers(blocks, 1), [])


class TestSchema(unittest.TestCase):
    def test_schema_loads_and_required(self):
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        for key in ("schema_version", "document", "ocr", "pages", "full_text", "manifest_patch"):
            self.assertIn(key, schema["required"])
        for key in ("doc_id", "doc_type", "source_file", "page_count", "detected_as"):
            self.assertIn(key, schema["properties"]["document"]["required"])

    def test_minimal_result_shape(self):
        minimal = {
            "schema_version": "1.0",
            "document": {"doc_id": "x", "doc_type": "announcement", "source_file": "原始公告/x.pdf",
                         "page_count": 1, "detected_as": "image_only"},
            "ocr": {"engine": "RapidOCR", "status": "ocr_parsed", "elapsed_seconds": 1.0,
                    "confidence_mean": 0.9, "block_count": 1, "text_char_count": 3},
            "pages": [{"page_no": 1, "blocks": [], "tables": [], "amounts": [], "page_text": "abc"}],
            "full_text": "abc",
            "manifest_patch": {"doc_id": "x", "parse_status": "ocr_parsed",
                               "prior_parse_status": "parsed", "ocr_required": True},
        }
        # 顶层必填
        for key in ("schema_version", "document", "ocr", "pages", "full_text", "manifest_patch"):
            self.assertIn(key, minimal)
        self.assertEqual(minimal["manifest_patch"]["parse_status"], "ocr_parsed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
