from __future__ import annotations

import base64
import sys
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

from build_ontology_definition import ENTITIES, build_definition  # noqa: E402


class OntologyDefinitionTests(unittest.TestCase):
    def setUp(self) -> None:
        payload = build_definition(
            "example.database.fabric.microsoft.com",
            "AdventureWorksJP",
            "AdventureWorksJPOntology",
            "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        )
        self.parts = {
            part["path"]: base64.b64decode(part["payload"]).decode("utf-8")
            for part in payload["definition"]["parts"]
        }

    def test_contains_entities_keys_and_bindings(self) -> None:
        self.assertEqual(len([path for path in self.parts if path.startswith("entities/")]), len(ENTITIES))
        customer = self.parts["entities/Customer.tmdl"]
        order = self.parts["entities/SalesOrder.tmdl"]
        self.assertIn("backingTable: DimCustomer", customer)
        self.assertIn("keyProperty: CustomerKey", customer)
        self.assertIn("valueColumn: DimCustomer.CustomerNameJa", customer)
        self.assertIn("resourceLink", order)
        self.assertIn("売上レポート", order)

    def test_contains_direct_query_tables_and_relationships(self) -> None:
        product = self.parts["tables/DimProduct.tmdl"]
        entity_relationships = self.parts["entityRelationships.tmdl"]
        expressions = self.parts["expressions.tmdl"]
        self.assertIn("mode: directQuery", product)
        self.assertIn('Schema="erp_gold"', product)
        self.assertIn('Sql.Database("example.database.fabric.microsoft.com", "AdventureWorksJP")', product)
        self.assertIn("let", expressions)
        self.assertNotIn("ServerParameter = ", expressions)
        self.assertIn("entityRelationship placedBy", entity_relationships)
        self.assertIn("relationship: rel_order_customer", entity_relationships)
        self.assertIn("entityRelationship hasLine", entity_relationships)

    def test_is_generation_2_ontology_shape(self) -> None:
        self.assertIn("compatibilityLevel: 1000000", self.parts["database.tmdl"])
        self.assertIn("ref namespace default", self.parts["model.tmdl"])
        self.assertIn("metadata", self.parts[".platform"])
        self.assertIn("Ontology", self.parts[".platform"])


if __name__ == "__main__":
    unittest.main()
