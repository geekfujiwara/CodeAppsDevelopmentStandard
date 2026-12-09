from __future__ import annotations

import base64
import json
import sys
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

from build_report_definition import add_visuals  # noqa: E402


class ReportDefinitionTests(unittest.TestCase):
    def setUp(self) -> None:
        base = {
            "definition": {
                "parts": [
                    {
                        "path": "definition/pages/sample/page.json",
                        "payload": base64.b64encode(
                            json.dumps(
                                {
                                    "$schema": "page",
                                    "name": "sample",
                                    "displayName": "Page 1",
                                    "displayOption": "FitToPage",
                                    "height": 720,
                                    "width": 1280,
                                }
                            ).encode("utf-8")
                        ).decode("ascii"),
                        "payloadType": "InlineBase64",
                    },
                    {
                        "path": "definition/pages/pages.json",
                        "payload": base64.b64encode(b"{}").decode("ascii"),
                        "payloadType": "InlineBase64",
                    },
                ]
            }
        }
        self.output = add_visuals(base)
        self.parts = self.output["definition"]["parts"]

    def test_adds_kpi_trend_and_customer_visuals(self) -> None:
        visual_paths = [part["path"] for part in self.parts if part["path"].endswith("/visual.json")]
        self.assertEqual(len(visual_paths), 10)
        payloads = [
            json.loads(base64.b64decode(part["payload"]))
            for part in self.parts
            if part["path"].endswith("/visual.json")
        ]
        types = [item["visual"]["visualType"] for item in payloads]
        self.assertEqual(types.count("cardVisual"), 5)
        self.assertIn("barChart", types)
        self.assertIn("lineChart", types)
        self.assertIn("tableEx", types)
        encoded = json.dumps(payloads, ensure_ascii=False)
        self.assertIn("受注額 JPY", encoded)
        self.assertIn("地域別受注額", encoded)
        self.assertIn("上位顧客", encoded)
        self.assertIn("顧客数", encoded)
        self.assertIn("受注状態別件数", encoded)
        self.assertIn("デモ換算", encoded)

    def test_renames_page_without_mutating_base_shape(self) -> None:
        page = next(part for part in self.parts if part["path"].endswith("/page.json"))
        page_json = json.loads(base64.b64decode(page["payload"]))
        self.assertEqual(page_json["displayName"], "ERP 売上概要")
        self.assertEqual(page_json["height"], 740)
        self.assertEqual(len([part for part in self.parts if "/mobile.json" in part["path"]]), 0)


if __name__ == "__main__":
    unittest.main()
