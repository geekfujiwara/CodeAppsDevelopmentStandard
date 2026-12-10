"""Build a generation-2 Fabric Ontology TMDL definition for the ERP demo."""

from __future__ import annotations

import argparse
import base64
import json
import re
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
        "properties": [column[0] for column in TABLES["DimCustomer"]],
    },
    "Address": {
        "table": "DimAddress",
        "key": "AddressKey",
        "synonyms": ["住所", "出荷先"],
        "properties": [column[0] for column in TABLES["DimAddress"]],
    },
    "Product": {
        "table": "DimProduct",
        "key": "ProductKey",
        "synonyms": ["製品", "商品"],
        "properties": [column[0] for column in TABLES["DimProduct"]],
    },
    "ProductCategory": {
        "table": "DimProductCategory",
        "key": "ProductCategoryKey",
        "synonyms": ["商品分類", "カテゴリ", "製品分類", "製品カテゴリ"],
        "properties": [column[0] for column in TABLES["DimProductCategory"]],
    },
    "SalesOrder": {
        "table": "FactSalesOrder",
        "key": "SalesOrderKey",
        "synonyms": ["受注", "注文"],
        "properties": [column[0] for column in TABLES["FactSalesOrder"]],
    },
    "SalesOrderLine": {
        "table": "FactSalesOrderLine",
        "key": "SalesOrderLineKey",
        "synonyms": ["受注明細", "注文明細"],
        "properties": [column[0] for column in TABLES["FactSalesOrderLine"]],
    },
}

PROPERTY_SEMANTICS = {
    "ProductCategoryKey": {
        "description": "商品カテゴリを識別する stable business key。",
        "synonyms": ["category key", "product category id", "カテゴリキー"],
    },
    "ParentProductCategoryKey": {
        "description": "親 ProductCategory のキー。階層カテゴリの上位ノードを示す。",
        "synonyms": ["parent category key", "parent product category id", "parent category"],
    },
    "CategoryNameJa": {
        "description": "日本語表示用のカテゴリ名。",
        "synonyms": ["category name jp", "japanese category name", "カテゴリ名"],
    },
    "CategoryNameOriginal": {
        "description": "元のソース値として取り込まれたカテゴリ名。",
        "synonyms": ["original category name", "source category name", "カテゴリ名（原文）"],
    },
    "CustomerKey": {
        "synonyms": ["customer key", "customer id", "顧客キー", "得意先ID"],
    },
    "CustomerNameOriginal": {
        "synonyms": ["original customer name", "source customer name", "顧客名（原文）"],
    },
    "CompanyNameOriginal": {
        "synonyms": ["original company name", "source company name", "会社名（原文）"],
    },
    "SalesPersonOriginal": {
        "synonyms": ["original sales person", "source sales person", "担当営業（原文）"],
    },
    "AddressKey": {
        "synonyms": ["address key", "address id", "住所キー"],
    },
    "AddressOriginal": {
        "synonyms": ["original address", "source address", "住所（原文）"],
    },
    "ProductKey": {
        "synonyms": ["product key", "product id", "製品キー", "商品ID"],
    },
    "ProductNumber": {
        "synonyms": ["product number", "item number", "品番", "商品番号"],
    },
    "ProductNameOriginal": {
        "synonyms": ["original product name", "source product name", "製品名（原文）"],
    },
    "ColorNameOriginal": {
        "synonyms": ["original color", "source color", "色（原文）"],
    },
    "SizeOriginal": {
        "synonyms": ["original size", "source size", "サイズ（原文）"],
    },
    "SalesOrderKey": {
        "synonyms": ["sales order key", "sales order id", "受注キー", "受注ID"],
    },
    "SalesOrderNumber": {
        "synonyms": ["sales order number", "order number", "受注番号", "注文番号"],
    },
    "ShipToAddressKey": {
        "synonyms": ["ship to address key", "shipping address id", "出荷先住所キー"],
    },
    "BillToAddressKey": {
        "synonyms": ["bill to address key", "billing address id", "請求先住所キー"],
    },
    "OrderStatusJa": {
        "synonyms": ["japanese order status", "order status jp", "受注状態"],
    },
    "OrderStatusOriginal": {
        "synonyms": ["original order status", "source status code", "受注状態コード"],
    },
    "SalesChannelJa": {
        "synonyms": ["japanese sales channel", "sales channel jp", "販売チャネル", "受注経路"],
    },
    "ShipMethodOriginal": {
        "synonyms": ["original ship method", "source shipping method", "配送方法（原文）"],
    },
    "SalesOrderLineKey": {
        "synonyms": ["sales order line key", "sales order line id", "受注明細キー"],
    },
    "SalesOrderDetailKey": {
        "synonyms": ["sales order detail key", "sales order detail id", "受注明細番号"],
    },
    "OrderQuantity": {
        "synonyms": ["order quantity", "quantity", "受注数量", "数量"],
    },
    "UnitPriceJPY": {
        "synonyms": ["unit price jpy", "yen unit price", "単価（円）"],
    },
    "LineTotalJPY": {
        "synonyms": ["line total jpy", "yen line total", "明細金額（円）", "売上明細（円）"],
    },
    "TotalDueJPY": {
        "synonyms": ["total due jpy", "yen total due", "受注額（円）", "請求合計（円）"],
    },
}

ONTOLOGY_RELATIONSHIPS = [
    *RELATIONSHIPS,
    (
        "hasParentCategory_join",
        "DimProductCategory.ParentProductCategoryKey",
        "DimProductCategory.ProductCategoryKey",
        True,
    ),
]

ENTITY_RELATIONSHIPS = [
    {
        "name": "placedBy",
        "source": "SalesOrder",
        "target": "Customer",
        "fromProperty": "CustomerKey",
        "toProperty": "CustomerKey",
        "relationship": "rel_order_customer",
        "synonyms": ["顧客が注文"],
    },
    {
        "name": "shipsTo",
        "source": "SalesOrder",
        "target": "Address",
        "fromProperty": "ShipToAddressKey",
        "toProperty": "AddressKey",
        "relationship": "rel_order_ship_address",
        "synonyms": ["配送先"],
    },
    {
        "name": "billsTo",
        "source": "SalesOrder",
        "target": "Address",
        "fromProperty": "BillToAddressKey",
        "toProperty": "AddressKey",
        "relationship": "rel_order_bill_address",
        "synonyms": ["請求先"],
    },
    {
        "name": "hasLine",
        "source": "SalesOrder",
        "target": "SalesOrderLine",
        "fromProperty": "SalesOrderKey",
        "toProperty": "SalesOrderKey",
        "relationship": "rel_line_order",
        "synonyms": ["受注明細"],
    },
    {
        "name": "forProduct",
        "source": "SalesOrderLine",
        "target": "Product",
        "fromProperty": "ProductKey",
        "toProperty": "ProductKey",
        "relationship": "rel_line_product",
        "synonyms": ["対象製品"],
    },
    {
        "name": "categorizedAs",
        "source": "Product",
        "target": "ProductCategory",
        "fromProperty": "ProductCategoryKey",
        "toProperty": "ProductCategoryKey",
        "relationship": "rel_product_category",
        "synonyms": ["商品分類"],
    },
    {
        "name": "hasParentCategory",
        "label": "hasParentCategory",
        "source": "ProductCategory",
        "target": "ProductCategory",
        "fromProperty": "ParentProductCategoryKey",
        "toProperty": "ProductCategoryKey",
        "relationship": "hasParentCategory_join",
        "synonyms": ["parent category", "sub-category of", "categorization parent"],
    },
]


def quote_identifier(text: str) -> str:
    if text.replace("_", "").isalnum() and not text[0].isdigit():
        return text
    return "'" + text.replace("'", "''") + "'"


def columns_by_name(table: str) -> dict[str, tuple[str, str, str, bool]]:
    return {column[0]: column for column in TABLES[table]}


def humanized_property_name(property_name: str) -> str:
    words = re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|\d+", property_name)
    return " ".join(words).lower()


def property_description(property_name: str, semantic_kind: str) -> str:
    configured = PROPERTY_SEMANTICS.get(property_name, {}).get("description")
    if configured:
        return str(configured)
    label = humanized_property_name(property_name)
    if property_name.endswith("Ja"):
        return f"{label.removesuffix(' ja')} の日本語業務表示値。固定 Seed の決定的デモ変換結果。"
    if property_name.endswith("Original"):
        return f"{label.removesuffix(' original')} の AdventureWorksLT 元値。監査・source 照合用。"
    if property_name.endswith("JPY"):
        return f"{label.removesuffix(' jpy')} の固定デモ換算値。1 USD = 150 JPY で実会計には使用しない。"
    if property_name.endswith("Demo"):
        return f"{label.removesuffix(' demo')} の synthetic demo 値。本番の連絡先として使用しない。"
    if semantic_kind == "key":
        return f"{label} は entity type を一意に識別する stable business key。"
    if semantic_kind == "key-reference":
        return f"{label} は別 entity type を参照する relationship binding key。"
    return f"{label} は curated `erp_gold` layer の業務属性。元 source table ではなく、業務利用向けの値。"


def property_synonyms(property_name: str) -> list[str]:
    configured = PROPERTY_SEMANTICS.get(property_name, {}).get("synonyms", [])
    if configured:
        return list(configured)
    label = humanized_property_name(property_name)
    synonyms = [label]
    if property_name.endswith("Ja"):
        base = label.removesuffix(" ja")
        synonyms.extend([f"japanese {base}", f"{base} jp"])
    elif property_name.endswith("Original"):
        base = label.removesuffix(" original")
        synonyms.extend([f"original {base}", f"source {base}"])
    elif property_name.endswith("JPY"):
        base = label.removesuffix(" jpy")
        synonyms.extend([f"{base} jpy", f"yen {base}"])
    elif property_name.endswith("Demo"):
        base = label.removesuffix(" demo")
        synonyms.extend([f"demo {base}", f"synthetic {base}"])
    elif property_name.endswith("Key"):
        base = label.removesuffix(" key")
        synonyms.extend([f"{base} key", f"{base} id"])
    return list(dict.fromkeys(synonyms))


def _require_column(reference: str) -> None:
    if "." not in reference:
        raise ValueError(f"Ontology relationship column is not table-qualified: {reference}")
    table, column = reference.split(".", 1)
    if table not in TABLES or column not in columns_by_name(table):
        raise ValueError(f"Ontology relationship references a missing column: {reference}")


def validate_ontology_contract(
    entities: dict,
    physical_relationships: list[tuple[str, str, str, bool]],
    entity_relationships: list[dict],
) -> None:
    if not physical_relationships:
        raise ValueError("Ontology definition has no physical relationship layer")
    if not entity_relationships:
        raise ValueError("Ontology definition has no entity relationship layer")
    for entity_name, config in entities.items():
        table = str(config["table"])
        if table not in TABLES:
            raise ValueError(f"{entity_name} references a missing table: {table}")
        available = columns_by_name(table)
        key = str(config["key"])
        properties = [str(property_name) for property_name in config["properties"]]
        if key not in properties:
            raise ValueError(f"{entity_name} key {key} is not included in ontology properties")
        if len(properties) != len(set(properties)):
            raise ValueError(f"{entity_name} contains duplicate ontology properties")
        missing = sorted(set(properties) - set(available))
        if missing:
            raise ValueError(f"{entity_name} references missing {table} columns: {missing}")

    physical_columns = {}
    for name, source, target, active in physical_relationships:
        if name in physical_columns:
            raise ValueError(f"Ontology definition has duplicate physical relationship: {name}")
        _require_column(source)
        _require_column(target)
        physical_columns[name] = (source, target)

    entity_relationship_names = set()
    referenced_relationships = set()
    for relationship in entity_relationships:
        name = str(relationship["name"])
        if name in entity_relationship_names:
            raise ValueError(f"Ontology definition has duplicate entity relationship: {name}")
        entity_relationship_names.add(name)
        if relationship["source"] not in entities or relationship["target"] not in entities:
            raise ValueError(f"{name} references an unknown entity")
        physical_name = str(relationship["relationship"])
        if physical_name not in physical_columns:
            raise ValueError(
                f"{name} references missing physical relationship: {physical_name}"
            )
        if physical_name in referenced_relationships:
            raise ValueError(f"{name} reuses physical relationship {physical_name}")
        referenced_relationships.add(physical_name)

        source_config = entities[str(relationship["source"])]
        target_config = entities[str(relationship["target"])]
        source_property = str(relationship["fromProperty"])
        target_property = str(relationship["toProperty"])
        if source_property not in source_config["properties"]:
            raise ValueError(
                f"{name} references missing source property "
                f"{relationship['source']}.{source_property}"
            )
        if target_property not in target_config["properties"]:
            raise ValueError(
                f"{name} references missing target property "
                f"{relationship['target']}.{target_property}"
            )
        direct_binding = (
            f"{source_config['table']}.{source_property}",
            f"{target_config['table']}.{target_property}",
        )
        reverse_binding = (direct_binding[1], direct_binding[0])
        if physical_columns[physical_name] not in {direct_binding, reverse_binding}:
            raise ValueError(
                f"{name} does not bind the declared source/target properties: "
                f"expected {direct_binding} or {reverse_binding}, "
                f"actual {physical_columns[physical_name]}"
            )
    missing_bindings = sorted(set(physical_columns) - referenced_relationships)
    if missing_bindings:
        raise ValueError(
            f"Ontology physical relationships are missing entity bindings: {missing_bindings}"
        )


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
        (
            f"/// AdventureWorksLT の日本語 ERP {entity_name} entity type。"
            " curated `erp_gold` layer のみを公開し、raw `SalesLT.*` は含めない。"
        ),
        f"entity {entity_name}",
        f"\tlineageTag: {stable_guid(f'ontology-entity:{entity_name}')}",
        f"\tbackingTable: {table}",
        f"\tkeyProperty: {key}",
    ]
    for property_name in config["properties"]:
        column_name, source_type, semantic_kind, _nullable = available[str(property_name)]
        lines.extend(
            [
                "",
                f"\t/// {property_description(column_name, semantic_kind)}",
                f"\tproperty {column_name}",
                f"\t\tdataType: {tmdl_data_type(source_type)}",
                f"\t\tlineageTag: {stable_guid(f'ontology-property:{entity_name}:{column_name}')}",
                "",
                "\t\tbackingConfiguration",
                f"\t\t\tvalueColumn: {table}.{column_name}",
            ]
        )
        for synonym in property_synonyms(column_name):
            lines.extend(["", f"\t\tsynonym {quote_identifier(synonym)}"])
    lines.append("")
    for synonym in config["synonyms"]:
        lines.append(f"\tsynonym {quote_identifier(str(synonym))}")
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
    for config in ENTITY_RELATIONSHIPS:
        name = str(config["name"])
        lines = [f"entityRelationship {quote_identifier(name)}"]
        if config.get("label"):
            lines.append(f"\tlabel: {config['label']}")
        lines.extend(
            [
                f"\tlineageTag: {stable_guid(f'ontology-entity-relationship:{name}')}",
                f"\tfromEntity: {config['source']}",
                f"\ttoEntity: {config['target']}",
                "",
                "\tbackingConfiguration",
                f"\t\trelationship: {config['relationship']}",
            ]
        )
        for synonym in config["synonyms"]:
            lines.extend(["", f"\tsynonym {quote_identifier(str(synonym))}"])
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def relationships_tmdl() -> str:
    blocks = []
    for name, source, target, active in ONTOLOGY_RELATIONSHIPS:
        lines = [f"relationship {name}", f"\tfromColumn: {source}", f"\ttoColumn: {target}"]
        if not active:
            lines.insert(1, "\tisActive: false")
        blocks.append("\n".join(lines))
    content = "\n\n".join(blocks) + "\n"
    if any(line.startswith("///") for line in content.splitlines()):
        raise ValueError("relationships.tmdl must not contain TMDL doc comments; Fabric rejects them")
    return content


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
    validate_ontology_contract(ENTITIES, ONTOLOGY_RELATIONSHIPS, ENTITY_RELATIONSHIPS)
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
        "description": (
            "Curated Japanese ERP ontology over erp_gold AdventureWorksLT demo data; "
            "raw SalesLT tables are intentionally excluded."
        ),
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
                "properties": sum(len(config["properties"]) for config in ENTITIES.values()),
                "out": str(output),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
