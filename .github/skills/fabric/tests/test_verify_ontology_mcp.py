from __future__ import annotations

import sys
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

from verify_ontology_mcp import (  # noqa: E402
    contains_number,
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
                "SalesOrder.CustomerKey -> Customer.CustomerKey; "
                "SalesOrderLine.SalesOrderKey -> SalesOrder.SalesOrderKey"
            )
        )
        self.assertFalse(contains_relationship_terms("SalesOrder は Customer に関連します"))


if __name__ == "__main__":
    unittest.main()
