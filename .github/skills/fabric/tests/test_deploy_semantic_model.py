from __future__ import annotations

import base64
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

from deploy_semantic_model import (  # noqa: E402
    list_models,
    select_model,
    verify_definition_content,
)
from deploy_ontology import (  # noqa: E402
    list_ontologies,
    preserve_existing_lineage_tags,
    select_ontology,
    verify_source_binding,
)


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

    def test_fabric_unquotes_non_space_synonyms(self) -> None:
        expected = {
            "parts": [
                part(
                    "entities/ProductCategory.tmdl",
                    "entity ProductCategory\n"
                    "\tproperty CategoryNameOriginal\n"
                    "\t\tsynonym 'カテゴリ名（原文）'\n",
                )
            ]
        }
        actual = {
            "parts": [
                part(
                    "entities/ProductCategory.tmdl",
                    "entity ProductCategory\n"
                    "\tproperty CategoryNameOriginal\n"
                    "\t\tsynonym カテゴリ名（原文）\n",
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

    def test_ontology_update_preserves_existing_agent_lineage_tags(self) -> None:
        actual_tag = "-".join(("aaaaaaaa", "bbbb", "cccc", "dddd", "eeeeeeeeeeee"))
        generated_tag = "-".join(("11111111", "2222", "3333", "4444", "555555555555"))
        actual = {
            "parts": [
                part(
                    "entityRelationships.tmdl",
                    "entityRelationship hasParentCategory\n"
                    f"\tlineageTag: {actual_tag}\n"
                    "\tfromEntity: ProductCategory\n"
                    "\ttoEntity: ProductCategory\n",
                )
            ]
        }
        expected = {
            "parts": [
                part(
                    "entityRelationships.tmdl",
                    "entityRelationship hasParentCategory\n"
                    f"\tlineageTag: {generated_tag}\n"
                    "\tfromEntity: ProductCategory\n"
                    "\ttoEntity: ProductCategory\n",
                )
            ]
        }
        merged, preserved = preserve_existing_lineage_tags(actual, expected)
        decoded = base64.b64decode(merged["parts"][0]["payload"]).decode("utf-8")
        self.assertEqual(preserved, 1)
        self.assertIn(f"lineageTag: {actual_tag}", decoded)
        self.assertNotIn(f"lineageTag: {generated_tag}", decoded)

    def test_ontology_name_selection_requires_unique_or_explicit_id(self) -> None:
        first = {"id": "ontology-1", "displayName": "AdventureWorksJP", "type": "Ontology"}
        second = {"id": "ontology-2", "displayName": "AdventureWorksJP", "type": "Ontology"}
        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
            select_ontology([first, second], "AdventureWorksJP")
        self.assertEqual(
            select_ontology([first, second], "AdventureWorksJP", "ontology-2"),
            second,
        )
        with self.assertRaisesRegex(RuntimeError, "display name"):
            select_ontology([first], "DifferentName", "ontology-1")

    def test_ontology_list_follows_continuation_tokens(self) -> None:
        responses = [
            (
                200,
                {
                    "value": [{"id": "ontology-1", "displayName": "One"}],
                    "continuationToken": "next-page",
                },
                {},
            ),
            (
                200,
                {"value": [{"id": "ontology-2", "displayName": "Two"}]},
                {},
            ),
        ]
        with patch("deploy_ontology.request", side_effect=responses) as request:
            items = list_ontologies("token", "workspace")
        self.assertEqual([item["id"] for item in items], ["ontology-1", "ontology-2"])
        self.assertIn("continuationToken=next-page", request.call_args_list[1].args[1])

    def test_model_name_selection_requires_unique_or_explicit_id(self) -> None:
        first = {"id": "model-1", "displayName": "ERP", "type": "SemanticModel"}
        second = {"id": "model-2", "displayName": "ERP", "type": "SemanticModel"}
        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
            select_model([first, second], "ERP")
        self.assertEqual(select_model([first, second], "ERP", "model-2"), second)
        with self.assertRaisesRegex(RuntimeError, "display name"):
            select_model([first], "Different", "model-1")

    def test_model_list_follows_continuation_uri(self) -> None:
        next_url = "https://api.fabric.microsoft.com/v1/workspaces/workspace/items?continuationToken=next"
        responses = [
            (
                200,
                {
                    "value": [{"id": "model-1", "displayName": "One"}],
                    "continuationUri": next_url,
                },
                {},
            ),
            (
                200,
                {"value": [{"id": "model-2", "displayName": "Two"}]},
                {},
            ),
        ]
        with patch("deploy_semantic_model.request", side_effect=responses) as request:
            items = list_models("token", "workspace")
        self.assertEqual([item["id"] for item in items], ["model-1", "model-2"])
        self.assertEqual(request.call_args_list[1].args[1], next_url)


if __name__ == "__main__":
    unittest.main()
