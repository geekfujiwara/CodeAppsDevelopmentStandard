"""Build a generation-2 Fabric Ontology TMDL definition for the ERP demo."""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from build_semantic_model_definition import RELATIONSHIPS, SCHEMA, TABLES, stable_guid, tmdl_data_type  # noqa: E402


ENTITIES = {
    "Customer": {
        "table": "DimCustomer",
        "key": "CustomerKey",
        "synonyms": ["顧客", "得意先"],
        "properties": [
            "CustomerKey",
            "CustomerNameJa",
            "CompanyNameJa",
            "SalesPersonNameJa",
            "EmailAddressDemo",
            "PhoneNumberDemo",
        ],
    },
    "Address": {
        "table": "DimAddress",
        "key": "AddressKey",
        "synonyms": ["住所", "出荷先"],
        "properties": [
            "AddressKey",
            "AddressLine1Ja",
            "CityJa",
            "RegionJa",
            "CountryRegionJa",
            "PostalCodeDemo",
        ],
    },
    "Product": {
        "table": "DimProduct",
        "key": "ProductKey",
        "synonyms": ["製品", "商品"],
        "properties": [
            "ProductKey",
            "ProductNumber",
            "ProductNameJa",
            "ProductCategoryKey",
            "CategoryNameJa",
            "ColorNameJa",
            "StandardCostJPY",
            "ListPriceJPY",
        ],
    },
    "ProductCategory": {
        "table": "DimProductCategory",
        "key": "ProductCategoryKey",
        "synonyms": ["商品分類", "カテゴリ"],
        "properties": [
            "ProductCategoryKey",
            "ParentProductCategoryKey",
            "CategoryNameJa",
        ],
    },
    "SalesOrder": {
        "table": "FactSalesOrder",
        "key": "SalesOrderKey",
        "synonyms": ["受注", "注文"],
        "properties": [
            "SalesOrderKey",
            "SalesOrderNumber",
            "CustomerKey",
            "ShipToAddressKey",
            "BillToAddressKey",
            "OrderDate",
            "DueDate",
            "ShipDate",
            "OrderStatusJa",
            "SalesChannelJa",
            "TotalDueJPY",
        ],
    },
    "SalesOrderLine": {
        "table": "FactSalesOrderLine",
        "key": "SalesOrderLineKey",
        "synonyms": ["受注明細", "注文明細"],
        "properties": [
            "SalesOrderLineKey",
            "SalesOrderKey",
            "SalesOrderDetailKey",
            "ProductKey",
            "OrderQuantity",
            "UnitPriceJPY",
            "LineTotalJPY",
        ],
    },
}

ENTITY_RELATIONSHIPS = [
    ("placedBy", "SalesOrder", "Customer", "rel_order_customer", ["顧客が注文"]),
    ("shipsTo", "SalesOrder", "Address", "rel_order_ship_address", ["配送先"]),
    ("billsTo", "SalesOrder", "Address", "rel_order_bill_address", ["請求先"]),
    ("hasLine", "SalesOrder", "SalesOrderLine", "rel_line_order", ["受注明細"]),
    ("forProduct", "SalesOrderLine", "Product", "rel_line_product", ["対象製品"]),
    ("categorizedAs", "Product", "ProductCategory", "rel_product_category", ["商品分類"]),
]


def quote_identifier(text: str) -> str:
    if text.replace("_", "").isalnum() and not text[0].isdigit():
        return text
    return "'" + text.replace("'", "''") + "'"


def columns_by_name(table: str) -> dict[str, tuple[str, str, str, bool]]:
    return {column[0]: column for column in TABLES[table]}


def table_tmdl(table: str, server: str, database: str) -> str:
    lines = [f"table {table}", f"\tlineageTag: {stable_guid(f'ontology-table:{table}')}"]
    for column_name, source_type, _semantic_kind, nullable in TABLES[table]:
        lines.extend(
            [
                "",
                f"\tcolumn {column_name}",
                f"\t\tdataType: {tmdl_data_type(source_type)}",
                f"\t\tisNullable: {'true' if nullable else 'false'}",
                f"\t\tlineageTag: {stable_guid(f'ontology-column:{table}:{column_name}')}",
                f"\t\tsourceColumn: {column_name}",
            ]
        )
        if source_type == "date":
            lines.append("\t\tformatString: Long Date")
        elif source_type == "int":
            lines.append("\t\tformatString: 0")
    lines.extend(
        [
            "",
            f"\tpartition {table} = m",
            "\t\tmode: directQuery",
            "\t\tsource =",
            "\t\t\t\tlet",
            f"\t\t\t\t    Source = Sql.Database({json.dumps(server)}, {json.dumps(database)}),",
            f'\t\t\t\t    {table} = Source{{[Schema="{SCHEMA}", Item="{table}"]}}[Data]',
            "\t\t\t\tin",
            f"\t\t\t\t    {table}",
            "",
            "\tannotation PBI_NavigationStepName = Navigation",
            "\tannotation PBI_ResultType = Table",
            "",
        ]
    )
    return "\n".join(lines)


def entity_tmdl(entity_name: str, report_workspace_id: str | None, report_id: str | None) -> str:
    config = ENTITIES[entity_name]
    table = str(config["table"])
    key = str(config["key"])
    available = columns_by_name(table)
    lines = [
        f"/// AdventureWorksLT の日本語 ERP {entity_name} entity type。",
        f"entity {entity_name}",
        f"\tlineageTag: {stable_guid(f'ontology-entity:{entity_name}')}",
        f"\tbackingTable: {table}",
        f"\tkeyProperty: {key}",
    ]
    for synonym in config["synonyms"]:
        lines.append(f"\tsynonym {synonym}")
    for property_name in config["properties"]:
        column_name, source_type, _semantic_kind, _nullable = available[str(property_name)]
        lines.extend(
            [
                "",
                f"\tproperty {column_name}",
                f"\t\tdataType: {tmdl_data_type(source_type)}",
                f"\t\tlineageTag: {stable_guid(f'ontology-property:{entity_name}:{column_name}')}",
                "",
                "\t\tbackingConfiguration",
                f"\t\t\tvalueColumn: {table}.{column_name}",
            ]
        )
    if entity_name == "SalesOrder" and report_workspace_id and report_id:
        lines.extend(
            [
                "",
                "\t/// Cowork と日常業務で利用する Power BI ERP report。",
                "\tresourceLink",
                "",
                "\t\titem",
                f"\t\t\tworkspaceId: {report_workspace_id}",
                f"\t\t\titemId: {report_id}",
                "",
                "\t\tsynonym 売上レポート",
            ]
        )
    return "\n".join(lines) + "\n"


def entity_relationships_tmdl() -> str:
    blocks = []
    for name, source, target, relationship, synonyms in ENTITY_RELATIONSHIPS:
        lines = [
            f"entityRelationship {quote_identifier(name)}",
            f"\tlineageTag: {stable_guid(f'ontology-entity-relationship:{name}')}",
            f"\tfromEntity: {source}",
            f"\ttoEntity: {target}",
            "",
            "\tbackingConfiguration",
            f"\t\trelationship: {relationship}",
        ]
        for synonym in synonyms:
            lines.append(f"\tsynonym {synonym}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def relationships_tmdl() -> str:
    blocks = []
    for name, source, target, active in RELATIONSHIPS:
        lines = [f"relationship {name}", f"\tfromColumn: {source}", f"\ttoColumn: {target}"]
        if not active:
            lines.insert(1, "\tisActive: false")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def expressions_tmdl(server: str, database: str) -> str:
    return "\n".join(
        [
            "expression DatabaseQuery =",
            "\t\tlet",
            f"\t\t    Source = Sql.Database({json.dumps(server)}, {json.dumps(database)})",
            "\t\tin",
            "\t\t    Source",
            f"\tlineageTag: {stable_guid('ontology-expression:DatabaseQuery')}",
            "",
        ]
    )


def build_parts(
    server: str,
    database: str,
    display_name: str,
    report_workspace_id: str | None,
    report_id: str | None,
) -> list[dict[str, str]]:
    model = [
        "model Model",
        "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
        "\tsourceQueryCulture: en-US",
        "",
        *(f"ref table {table}" for table in TABLES),
        *(f"ref entity {entity}" for entity in ENTITIES),
        "ref namespace default",
        "",
    ]
    text_parts: list[tuple[str, str]] = [
        (
            ".platform",
            json.dumps(
                {
                    "$schema": (
                        "https://developer.microsoft.com/json-schemas/fabric/gitIntegration/"
                        "platformProperties/2.0.0/schema.json"
                    ),
                    "metadata": {"type": "Ontology", "displayName": display_name},
                    "config": {
                        "version": "2.0",
                        "logicalId": "00000000-0000-0000-0000-000000000000",
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        ),
        ("database.tmdl", "database\n\tcompatibilityLevel: 1000000\n"),
        ("model.tmdl", "\n".join(model)),
        ("expressions.tmdl", expressions_tmdl(server, database)),
        ("relationships.tmdl", relationships_tmdl()),
        ("entityRelationships.tmdl", entity_relationships_tmdl()),
        ("namespaces/default.tmdl", "namespace default\n\tlineageTag: default\n"),
    ]
    text_parts.extend((f"tables/{table}.tmdl", table_tmdl(table, server, database)) for table in TABLES)
    text_parts.extend(
        (f"entities/{entity}.tmdl", entity_tmdl(entity, report_workspace_id, report_id))
        for entity in ENTITIES
    )
    return [
        {
            "path": path,
            "payload": base64.b64encode(content.encode("utf-8")).decode("ascii"),
            "payloadType": "InlineBase64",
        }
        for path, content in text_parts
    ]


def build_definition(
    server: str,
    database: str,
    display_name: str,
    report_workspace_id: str | None = None,
    report_id: str | None = None,
) -> dict:
    return {
        "displayName": display_name,
        "description": "Japanese ERP ontology for AdventureWorksLT demo data",
        "definition": {
            "parts": build_parts(server, database, display_name, report_workspace_id, report_id)
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--display-name", default="AdventureWorksJPOntology")
    parser.add_argument("--report-workspace-id")
    parser.add_argument("--report-id")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if bool(args.report_workspace_id) != bool(args.report_id):
        parser.error("--report-workspace-id and --report-id must be provided together")
    payload = build_definition(
        args.server,
        args.database,
        args.display_name,
        args.report_workspace_id,
        args.report_id,
    )
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": "generated",
                "displayName": args.display_name,
                "parts": len(payload["definition"]["parts"]),
                "entities": list(ENTITIES),
                "relationships": len(ENTITY_RELATIONSHIPS),
                "out": str(output),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
