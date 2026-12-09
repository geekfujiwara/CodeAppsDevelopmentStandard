from __future__ import annotations

import base64
import sys
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

from deploy_semantic_model import verify_definition_content  # noqa: E402
from deploy_ontology import verify_source_binding  # noqa: E402


def part(path: str, content: str) -> dict:
    return {
        "path": path,
        "payload": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        "payloadType": "InlineBase64",
    }


class DeploySemanticModelTests(unittest.TestCase):
    def test_exact_definition_round_trip_is_verified(self) -> None:
        expected = {
            "parts": [
                part("definition/model.tmdl", "model Sample\n"),
                part("definition/relationships.tmdl", "relationship r\n"),
            ]
        }
        self.assertEqual(
            verify_definition_content(expected, expected),
            ["definition/model.tmdl", "definition/relationships.tmdl"],
        )

    def test_fabric_property_reordering_and_defaults_are_verified(self) -> None:
        expected = {
            "parts": [
                part(
                    "definition/tables/FactSalesOrder.tmdl",
                    "table FactSalesOrder\n"
                    "\tcolumn SalesOrderKey\n"
                    "\t\tdataType: int64\n"
                    "\t\tisNullable: true\n"
                    "\t\tsourceColumn: SalesOrderKey\n"
                    "\tmeasure '受注件数' = 1\n",
                )
            ]
        }
        actual = {
            "parts": [
                part(
                    "definition/tables/FactSalesOrder.tmdl",
                    "table FactSalesOrder\n"
                    "\tcolumn SalesOrderKey\n"
                    "\t\tsourceColumn: SalesOrderKey\n"
                    "\t\tdataType: int64\n"
                    "\tmeasure 受注件数 = 1\n",
                )
            ]
        }
        verify_definition_content(actual, expected)

    def test_changed_measure_expression_is_rejected(self) -> None:
        expected = {"parts": [part("definition/tables/FactSalesOrder.tmdl", "measure '受注額 JPY' = 1\n")]}
        stale = {"parts": [part("definition/tables/FactSalesOrder.tmdl", "measure '受注額 JPY' = 2\n")]}
        with self.assertRaisesRegex(RuntimeError, "FactSalesOrder"):
            verify_definition_content(stale, expected)

    def test_source_columns_cannot_move_between_column_blocks(self) -> None:
        expected = {
            "parts": [
                part(
                    "definition/tables/FactSalesOrder.tmdl",
                    "table FactSalesOrder\n"
                    "\tcolumn CustomerKey\n"
                    "\t\tsourceColumn: CustomerKey\n"
                    "\tcolumn SalesOrderKey\n"
                    "\t\tsourceColumn: SalesOrderKey\n",
                )
            ]
        }
        stale = {
            "parts": [
                part(
                    "definition/tables/FactSalesOrder.tmdl",
                    "table FactSalesOrder\n"
                    "\tcolumn CustomerKey\n"
                    "\t\tsourceColumn: SalesOrderKey\n"
                    "\tcolumn SalesOrderKey\n"
                    "\t\tsourceColumn: CustomerKey\n",
                )
            ]
        }
        with self.assertRaisesRegex(RuntimeError, "FactSalesOrder"):
            verify_definition_content(stale, expected)

    def test_changed_part_set_is_rejected(self) -> None:
        expected = {"parts": [part("definition/model.tmdl", "model Sample\n")]}
        stale = {
            "parts": [
                part("definition/model.tmdl", "model Sample\n"),
                part("definition/tables/Unexpected.tmdl", "table Unexpected\n"),
            ]
        }
        with self.assertRaisesRegex(RuntimeError, "unexpected="):
            verify_definition_content(stale, expected)

    def test_ontology_service_binding_matches_target_sql_item(self) -> None:
        workspace = "-".join(("11111111", "2222", "3333", "4444", "555555555555"))
        database = "-".join(("aaaaaaaa", "bbbb", "cccc", "dddd", "eeeeeeeeeeee"))
        expected = {
            "parts": [
                part(
                    "expressions.tmdl",
                    f'expression Source = Sql.Database("server.fabric.microsoft.com", '
                    f'"AdventureWorksJPDB-{database}")\n',
                )
            ]
        }
        actual = {
            "parts": [
                part(
                    "expressions.tmdl",
                    f'expression Source = Sql.Database("ONT_ALM_SQL_ENDPOINT", '
                    f'"ONT_ALM_SQL_DATABASE-SQLDatabase:{workspace}:{database}")\n'
                    f'expression Table = Sql.Database("ONT_ALM_SQL_ENDPOINT", '
                    f'"ONT_ALM_SQL_DATABASE-SQLDatabase:{workspace}:{database}")\n',
                )
            ]
        }
        expected["parts"].append(
            part(
                "tables/FactSalesOrder.tmdl",
                f'table FactSalesOrder\n'
                f'\tpartition Source = m\n'
                f'\t\tsource = Sql.Database("server.fabric.microsoft.com", '
                f'"AdventureWorksJPDB-{database}")\n',
            )
        )
        verify_source_binding(actual, expected, workspace)
        invalid_endpoint = {
            "parts": [
                part(
                    "expressions.tmdl",
                    f'expression Source = Sql.Database("WRONG_ENDPOINT", '
                    f'"ONT_ALM_SQL_DATABASE-SQLDatabase:{workspace}:{database}")\n'
                    f'expression Table = Sql.Database("ONT_ALM_SQL_ENDPOINT", '
                    f'"ONT_ALM_SQL_DATABASE-SQLDatabase:{workspace}:{database}")\n',
                )
            ]
        }
        with self.assertRaisesRegex(RuntimeError, "source binding"):
            verify_source_binding(invalid_endpoint, expected, workspace)
        with self.assertRaisesRegex(RuntimeError, "stale"):
            verify_source_binding(
                actual,
                expected,
                "-".join(("99999999", "9999", "9999", "9999", "999999999999")),
            )


if __name__ == "__main__":
    unittest.main()
