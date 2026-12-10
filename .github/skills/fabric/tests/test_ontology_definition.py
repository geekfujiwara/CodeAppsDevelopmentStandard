from __future__ import annotations

import base64
import copy
import sys
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

from build_ontology_definition import (  # noqa: E402
    ENTITIES,
    ENTITY_RELATIONSHIPS,
    ONTOLOGY_RELATIONSHIPS,
    build_definition,
    validate_ontology_contract,
)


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
        self.assertEqual(sum(len(config["properties"]) for config in ENTITIES.values()), 63)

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
        self.assertIn("entityRelationship hasParentCategory", entity_relationships)
        self.assertIn("relationship: hasParentCategory_join", entity_relationships)
        relationships = self.parts["relationships.tmdl"]
        self.assertIn("relationship hasParentCategory_join", relationships)
        self.assertIn("DimProductCategory.ParentProductCategoryKey", relationships)
        self.assertIn("DimProductCategory.ProductCategoryKey", relationships)
        self.assertIn("isActive: false", relationships)
        self.assertNotIn("///", relationships)

    def test_enriches_product_category_from_first_generation(self) -> None:
        category = self.parts["entities/ProductCategory.tmdl"]
        for property_name in (
            "ProductCategoryKey",
            "ParentProductCategoryKey",
            "CategoryNameJa",
            "CategoryNameOriginal",
        ):
            self.assertIn(f"property {property_name}", category)
            self.assertIn(f"valueColumn: DimProductCategory.{property_name}", category)
        self.assertIn("親 ProductCategory のキー。階層カテゴリの上位ノードを示す。", category)
        self.assertIn("日本語表示用のカテゴリ名。", category)
        self.assertIn("元のソース値として取り込まれたカテゴリ名。", category)
        self.assertIn("parent category key", category)
        self.assertIn("カテゴリ名（原文）", category)

    def test_every_entity_property_has_description_and_synonym(self) -> None:
        for entity_name, config in ENTITIES.items():
            with self.subTest(entity=entity_name):
                content = self.parts[f"entities/{entity_name}.tmdl"]
                property_count = len(config["properties"])
                self.assertEqual(content.count("\n\tproperty "), property_count)
                self.assertGreaterEqual(content.count("\n\t/// "), property_count)
                self.assertGreaterEqual(content.count("\n\t\tsynonym "), property_count)

    def test_contract_rejects_missing_columns_or_relationship_layer(self) -> None:
        invalid_entities = copy.deepcopy(ENTITIES)
        invalid_entities["Customer"]["properties"].append("MissingCustomerColumn")
        with self.assertRaisesRegex(ValueError, "missing DimCustomer columns"):
            validate_ontology_contract(
                invalid_entities,
                ONTOLOGY_RELATIONSHIPS,
                ENTITY_RELATIONSHIPS,
            )
        with self.assertRaisesRegex(ValueError, "no physical relationship layer"):
            validate_ontology_contract(ENTITIES, [], ENTITY_RELATIONSHIPS)
        invalid_relationships = copy.deepcopy(ENTITY_RELATIONSHIPS)
        invalid_relationships[0]["relationship"] = "rel_line_product"
        invalid_relationships[4]["relationship"] = "rel_order_customer"
        with self.assertRaisesRegex(ValueError, "does not bind"):
            validate_ontology_contract(
                ENTITIES,
                ONTOLOGY_RELATIONSHIPS,
                invalid_relationships,
            )

    def test_is_generation_2_ontology_shape(self) -> None:
        self.assertIn("compatibilityLevel: 1000000", self.parts["database.tmdl"])
        self.assertIn("ref namespace default", self.parts["model.tmdl"])
        self.assertIn("metadata", self.parts[".platform"])
        self.assertIn("Ontology", self.parts[".platform"])


if __name__ == "__main__":
    unittest.main()
