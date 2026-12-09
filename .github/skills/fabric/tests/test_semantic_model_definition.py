from __future__ import annotations

import base64
import json
import sys
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

from build_semantic_model_definition import TABLES, build_definition  # noqa: E402


class SemanticModelDefinitionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = build_definition(
            "example.database.fabric.microsoft.com",
            "AdventureWorksJP",
            "AdventureWorksJP Semantic Model",
        )
        self.parts = {
            part["path"]: base64.b64decode(part["payload"]).decode("utf-8")
            for part in self.payload["definition"]["parts"]
        }

    def test_contains_all_gold_tables_and_direct_query(self) -> None:
        table_parts = [part for part in self.parts if part.startswith("definition/tables/")]
        self.assertEqual(len(table_parts), len(TABLES))
        for table in TABLES:
            source = self.parts[f"definition/tables/{table}.tmdl"]
            self.assertIn("mode: directQuery", source)
            self.assertIn('Schema="erp_gold"', source)
            self.assertIn(f'Item="{table}"', source)

    def test_contains_relationships_and_japanese_measures(self) -> None:
        model = self.parts["definition/model.tmdl"]
        relationships = self.parts["definition/relationships.tmdl"]
        line = self.parts["definition/tables/FactSalesOrderLine.tmdl"]
        order = self.parts["definition/tables/FactSalesOrder.tmdl"]
        customer = self.parts["definition/tables/DimCustomer.tmdl"]
        for table in TABLES:
            self.assertIn(f"ref table {table}", model)
        self.assertIn("rel_line_product", relationships)
        self.assertIn("rel_order_bill_address", relationships)
        self.assertIn("isActive: false", relationships)
        self.assertIn("売上高 JPY", line)
        self.assertIn("受注件数", order)
        self.assertIn("顧客数", customer)
        self.assertIn("デモ値注記", order)
        self.assertIn("RELATED", line)

    def test_payload_uses_official_definition_shape(self) -> None:
        encoded = json.dumps(self.payload, ensure_ascii=False)
        self.assertIn("definition.pbism", encoded)
        self.assertIn(".platform", encoded)
        self.assertIn("InlineBase64", encoded)
        self.assertNotIn("accessToken", encoded)


if __name__ == "__main__":
    unittest.main()
