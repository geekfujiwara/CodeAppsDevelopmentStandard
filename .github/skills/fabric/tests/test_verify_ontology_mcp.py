from __future__ import annotations

import sys
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

from verify_ontology_mcp import (  # noqa: E402
    contains_expected_values,
    contains_hierarchy_terms,
    contains_number,
    contains_product_terms,
    contains_relationship_terms,
    parse_sse_or_json,
    text_arguments,
)


class VerifyOntologyMcpTests(unittest.TestCase):
    def test_parses_json_and_sse_payloads(self) -> None:
        self.assertEqual(parse_sse_or_json('{"jsonrpc":"2.0","id":1}'), {"jsonrpc": "2.0", "id": 1})
        self.assertEqual(
            parse_sse_or_json('event: message\ndata: {"jsonrpc":"2.0","id":2}\n\n'),
            {"jsonrpc": "2.0", "id": 2},
        )

    def test_maps_single_text_argument(self) -> None:
        tool = {
            "inputSchema": {
                "required": ["query"],
                "properties": {"query": {"type": "string"}},
            }
        }
        self.assertEqual(text_arguments(tool, "受注件数"), {"query": "受注件数"})
        array_tool = {
            "inputSchema": {
                "required": ["queries"],
                "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            }
        }
        self.assertEqual(text_arguments(array_tool, "受注件数"), {"queries": ["受注件数"]})

    def test_matches_formatted_currency_without_rounding(self) -> None:
        self.assertTrue(contains_number("TotalDueJPY は ¥143,445,539.1900 です", "143445539.1900"))
        self.assertFalse(contains_number("TotalDueJPY は ¥143,445,539.27 です", "143445539.1900"))
        self.assertFalse(contains_number("TotalDueJPY は ¥143,445,539.191 です", "143445539.1900"))
        self.assertFalse(contains_number("TotalDueJPY は ¥1,143,445,539.19 です", "143445539.1900"))

    def test_relationship_answer_requires_both_keys(self) -> None:
        self.assertTrue(
            contains_relationship_terms(
                "placedBy: SalesOrder.CustomerKey -> Customer.CustomerKey"
            )
        )
        self.assertFalse(contains_relationship_terms("Customer を参照します"))

    def test_product_answer_requires_for_product_direction(self) -> None:
        self.assertTrue(
            contains_product_terms(
                "forProduct: SalesOrderLine.ProductKey -> Product.ProductKey"
            )
        )
        self.assertFalse(contains_product_terms("SalesOrderLine から Product を参照"))

    def test_traversal_answer_requires_known_sql_values(self) -> None:
        answer = (
            "SalesOrderNumber SO71774 -> placedBy -> CustomerKey 29847, "
            "佐藤 健太, 東都商会（デモ会社 29847）"
        )
        self.assertTrue(
            contains_expected_values(
                answer,
                ("placedBy", "29847", "佐藤 健太", "東都商会（デモ会社 29847）"),
            )
        )
        self.assertFalse(
            contains_expected_values(answer, ("placedBy", "99999", "佐藤 健太"))
        )

    def test_hierarchy_answer_requires_relationship_and_both_category_keys(self) -> None:
        self.assertTrue(
            contains_hierarchy_terms(
                "ProductCategory.hasParentCategory: "
                "ParentProductCategoryKey -> ProductCategoryKey"
            )
        )
        self.assertFalse(
            contains_hierarchy_terms(
                "ProductCategory の親子関係は ParentProductCategoryKey で表します"
            )
        )


if __name__ == "__main__":
    unittest.main()
