"""Build a Fabric semantic model definition for the Japanese ERP demo."""

from __future__ import annotations

import argparse
import base64
import json
import uuid
from pathlib import Path


SCHEMA = "erp_gold"
TABLES: dict[str, list[tuple[str, str, str, bool]]] = {
    "DimProductCategory": [
        ("ProductCategoryKey", "int", "key", False),
        ("ParentProductCategoryKey", "int", "numeric", True),
        ("CategoryNameJa", "string", "label", False),
        ("CategoryNameOriginal", "string", "hidden", False),
    ],
    "DimProduct": [
        ("ProductKey", "int", "key", False),
        ("ProductNumber", "string", "attribute", False),
        ("ProductNameJa", "string", "label", False),
        ("ProductNameOriginal", "string", "hidden", False),
        ("ProductCategoryKey", "int", "key-reference", True),
        ("CategoryNameJa", "string", "attribute", False),
        ("ColorNameJa", "string", "attribute", False),
        ("ColorNameOriginal", "string", "hidden", True),
        ("SizeOriginal", "string", "hidden", True),
        ("StandardCostOriginal", "number", "hidden", True),
        ("ListPriceOriginal", "number", "hidden", True),
        ("StandardCostJPY", "number", "numeric", True),
        ("ListPriceJPY", "number", "numeric", True),
    ],
    "DimAddress": [
        ("AddressKey", "int", "key", False),
        ("AddressLine1Ja", "string", "attribute", False),
        ("CityJa", "string", "attribute", True),
        ("RegionJa", "string", "attribute", True),
        ("CountryRegionJa", "string", "attribute", False),
        ("PostalCodeDemo", "string", "attribute", False),
        ("AddressOriginal", "string", "hidden", False),
    ],
    "DimCustomer": [
        ("CustomerKey", "int", "key", False),
        ("CustomerNameJa", "string", "label", False),
        ("CustomerNameOriginal", "string", "hidden", False),
        ("CompanyNameJa", "string", "attribute", False),
        ("CompanyNameOriginal", "string", "hidden", True),
        ("SalesPersonNameJa", "string", "attribute", True),
        ("SalesPersonOriginal", "string", "hidden", True),
        ("EmailAddressDemo", "string", "attribute", False),
        ("PhoneNumberDemo", "string", "attribute", False),
    ],
    "FactSalesOrder": [
        ("SalesOrderKey", "int", "key", False),
        ("SalesOrderNumber", "string", "label", False),
        ("CustomerKey", "int", "key-reference", False),
        ("ShipToAddressKey", "int", "key-reference", True),
        ("BillToAddressKey", "int", "key-reference", True),
        ("OrderDate", "date", "attribute", True),
        ("DueDate", "date", "attribute", True),
        ("ShipDate", "date", "attribute", True),
        ("OrderStatusJa", "string", "attribute", False),
        ("OrderStatusOriginal", "int", "hidden", False),
        ("SalesChannelJa", "string", "attribute", False),
        ("ShipMethodOriginal", "string", "hidden", False),
        ("SubTotalOriginal", "number", "numeric", True),
        ("TaxAmountOriginal", "number", "numeric", True),
        ("FreightOriginal", "number", "numeric", True),
        ("TotalDueOriginal", "number", "numeric", True),
        ("SubTotalJPY", "number", "numeric", True),
        ("TaxAmountJPY", "number", "numeric", True),
        ("FreightJPY", "number", "numeric", True),
        ("TotalDueJPY", "number", "numeric", True),
    ],
    "FactSalesOrderLine": [
        ("SalesOrderLineKey", "string", "key", False),
        ("SalesOrderKey", "int", "key-reference", False),
        ("SalesOrderDetailKey", "int", "key-reference", False),
        ("ProductKey", "int", "key-reference", False),
        ("OrderQuantity", "int", "numeric", False),
        ("UnitPriceOriginal", "number", "numeric", True),
        ("UnitPriceDiscountOriginal", "number", "numeric", True),
        ("LineTotalOriginal", "number", "numeric", True),
        ("UnitPriceJPY", "number", "numeric", True),
        ("LineTotalJPY", "number", "numeric", True),
    ],
}

RELATIONSHIPS = [
    ("rel_product_category", "DimProduct.ProductCategoryKey", "DimProductCategory.ProductCategoryKey", True),
    ("rel_order_customer", "FactSalesOrder.CustomerKey", "DimCustomer.CustomerKey", True),
    ("rel_order_ship_address", "FactSalesOrder.ShipToAddressKey", "DimAddress.AddressKey", True),
    ("rel_order_bill_address", "FactSalesOrder.BillToAddressKey", "DimAddress.AddressKey", False),
    ("rel_line_order", "FactSalesOrderLine.SalesOrderKey", "FactSalesOrder.SalesOrderKey", True),
    ("rel_line_product", "FactSalesOrderLine.ProductKey", "DimProduct.ProductKey", True),
]

MEASURES = {
    "DimCustomer": [
        ("顧客数", "DISTINCTCOUNT('DimCustomer'[CustomerKey])"),
    ],
    "FactSalesOrderLine": [
        ("売上高 JPY", "SUM('FactSalesOrderLine'[LineTotalJPY])"),
        (
            "粗利概算 JPY",
            "SUMX('FactSalesOrderLine', 'FactSalesOrderLine'[LineTotalJPY] - "
            "'FactSalesOrderLine'[OrderQuantity] * RELATED('DimProduct'[StandardCostJPY]))",
        ),
        ("受注数量", "SUM('FactSalesOrderLine'[OrderQuantity])"),
        ("平均販売単価 JPY", "DIVIDE([売上高 JPY], [受注数量])"),
    ],
    "FactSalesOrder": [
        ("受注額 JPY", "SUM('FactSalesOrder'[TotalDueJPY])"),
        ("受注件数", "DISTINCTCOUNT('FactSalesOrder'[SalesOrderKey])"),
        ("平均受注額 JPY", "DIVIDE([受注額 JPY], [受注件数])"),
        ("デモ値注記", '"固定デモ換算 1 USD = 150 JPY。実会計・税務・為替には使用しません。"'),
    ],
}


def stable_guid(name: str) -> str:
    # Keep this namespace stable across skill renames so deployed lineage tags do not change.
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://fabric-iq-erp-demo/{name}"))


def tmdl_data_type(source_type: str) -> str:
    if source_type == "int":
        return "int64"
    if source_type == "number":
        return "double"
    if source_type == "date":
        return "dateTime"
    return "string"


def quote_identifier(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def table_tmdl(table_name: str) -> str:
    lines = [f"table {table_name}", f"\tlineageTag: {stable_guid(f'table:{table_name}')}"]
    for measure_name, expression in MEASURES.get(table_name, []):
        lines.extend(
            [
                "",
                f"\tmeasure {quote_identifier(measure_name)} = {expression}",
                f"\t\tlineageTag: {stable_guid(f'measure:{table_name}:{measure_name}')}",
            ]
        )
    for column_name, source_type, semantic_kind, nullable in TABLES[table_name]:
        lines.extend(
            [
                "",
                f"\tcolumn {column_name}",
                f"\t\tdataType: {tmdl_data_type(source_type)}",
                f"\t\tisNullable: {'true' if nullable else 'false'}",
                f"\t\tlineageTag: {stable_guid(f'column:{table_name}:{column_name}')}",
                "\t\tsummarizeBy: " + ("sum" if semantic_kind == "numeric" else "none"),
                f"\t\tsourceColumn: {column_name}",
            ]
        )
        if semantic_kind == "key":
            lines.append("\t\tisKey")
        if semantic_kind == "label":
            lines.append("\t\tisDefaultLabel")
        if semantic_kind == "hidden":
            lines.append("\t\tisHidden")
        if source_type == "date":
            lines.append("\t\tformatString: Long Date")
        elif source_type == "int":
            lines.append("\t\tformatString: 0")

        lines.extend(
            [
                "",
                "\t\tannotation SummarizationSetBy = Automatic",
            ]
        )
        if source_type == "date":
            lines.append("\t\tannotation UnderlyingDateTimeDataType = Date")

    safe_step = table_name
    lines.extend(
        [
            "",
            f"\tpartition {table_name} = m",
            "\t\tmode: directQuery",
            "\t\tsource =",
            "\t\t\t\tlet",
            "\t\t\t\t    Source = Sql.Database(ServerParameter, DatabaseParameter),",
            f'\t\t\t\t    {safe_step} = Source{{[Schema="{SCHEMA}", Item="{table_name}"]}}[Data]',
            "\t\t\t\tin",
            f"\t\t\t\t    {safe_step}",
            "",
            "\tannotation PBI_NavigationStepName = Navigation",
            "\tannotation PBI_ResultType = Table",
            "",
        ]
    )
    return "\n".join(lines)


def expressions_tmdl(server: str, database: str) -> str:
    server_json = json.dumps(server, ensure_ascii=False)
    database_json = json.dumps(database, ensure_ascii=False)
    return "\n".join(
        [
            f"expression ServerParameter = {server_json} meta "
            f"[IsParameterQuery=true, List={{{server_json}}}, DefaultValue={server_json}, "
            'Type="Text", IsParameterQueryRequired=true]',
            f"\tlineageTag: {stable_guid('expression:ServerParameter')}",
            "",
            "\tannotation PBI_NavigationStepName = Navigation",
            "\tannotation PBI_ResultType = Text",
            "",
            f"expression DatabaseParameter = {database_json} meta "
            f"[IsParameterQuery=true, List={{{database_json}}}, DefaultValue={database_json}, "
            'Type="Text", IsParameterQueryRequired=true]',
            f"\tlineageTag: {stable_guid('expression:DatabaseParameter')}",
            "",
            "\tannotation PBI_NavigationStepName = Navigation",
            "\tannotation PBI_ResultType = Text",
            "",
        ]
    )


def relationships_tmdl() -> str:
    blocks = []
    for name, source, target, active in RELATIONSHIPS:
        lines = [f"relationship {name}", f"\tfromColumn: {source}", f"\ttoColumn: {target}"]
        if not active:
            lines.insert(1, "\tisActive: false")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def build_parts(server: str, database: str, display_name: str) -> list[dict[str, str]]:
    parts: list[tuple[str, str]] = [
        (
            "definition/database.tmdl",
            "database\n\tcompatibilityLevel: 1600\n",
        ),
        (
            "definition/model.tmdl",
            "\n".join(
                [
                    "model Model",
                    "\tculture: ja-JP",
                    "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
                    "\tsourceQueryCulture: en-US",
                    "\tdiscourageImplicitMeasures",
                    "\tdataAccessOptions",
                    "\t\tlegacyRedirects",
                    "\t\treturnErrorValuesAsNull",
                    "",
                    "annotation __PBI_TimeIntelligenceEnabled = 1",
                    "",
                    *(f"ref table {name}" for name in TABLES),
                    "",
                ]
            ),
        ),
        ("definition/expressions.tmdl", expressions_tmdl(server, database)),
        ("definition/relationships.tmdl", relationships_tmdl()),
        (
            "definition.pbism",
            json.dumps(
                {
                    "$schema": (
                        "https://developer.microsoft.com/json-schemas/fabric/item/"
                        "semanticModel/definitionProperties/1.0.0/schema.json"
                    ),
                    "version": "4.2",
                    "settings": {"qnaEnabled": True},
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        ),
        (
            ".platform",
            json.dumps(
                {
                    "$schema": (
                        "https://developer.microsoft.com/json-schemas/fabric/gitIntegration/"
                        "platformProperties/2.0.0/schema.json"
                    ),
                    "metadata": {"type": "SemanticModel", "displayName": display_name},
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
    ]
    parts[4:4] = [
        (f"definition/tables/{table_name}.tmdl", table_tmdl(table_name))
        for table_name in TABLES
    ]
    return [
        {
            "path": path,
            "payload": base64.b64encode(content.encode("utf-8")).decode("ascii"),
            "payloadType": "InlineBase64",
        }
        for path, content in parts
    ]


def build_definition(server: str, database: str, display_name: str) -> dict:
    return {
        "displayName": display_name,
        "description": "Japanese ERP model over AdventureWorksLT demo gold tables",
        "definition": {"parts": build_parts(server, database, display_name)},
    }


def write_definition_files(out_dir: Path, payload: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for part in payload["definition"]["parts"]:
        path = out_dir / part["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(part["payload"]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--display-name", default="AdventureWorksJP Semantic Model")
    parser.add_argument("--out", required=True)
    parser.add_argument("--out-dir")
    args = parser.parse_args(argv)
    payload = build_definition(args.server, args.database, args.display_name)
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.out_dir:
        write_definition_files(Path(args.out_dir), payload)
    print(
        json.dumps(
            {
                "status": "generated",
                "displayName": args.display_name,
                "parts": len(payload["definition"]["parts"]),
                "tables": list(TABLES),
                "out": str(output),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
