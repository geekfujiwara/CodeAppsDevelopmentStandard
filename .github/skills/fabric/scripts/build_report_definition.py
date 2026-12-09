"""Add Japanese ERP KPI visuals to a Fabric PBIR report definition."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path


VISUAL_SCHEMA = (
    "https://developer.microsoft.com/json-schemas/fabric/item/report/"
    "definition/visualContainer/2.7.0/schema.json"
)


def visual_id(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:20]


def column_projection(entity: str, column: str) -> dict:
    query_ref = f"{entity}.{column}"
    return {
        "field": {
            "Column": {
                "Expression": {"SourceRef": {"Entity": entity}},
                "Property": column,
            }
        },
        "queryRef": query_ref,
        "nativeQueryRef": column,
        "active": True,
    }


def measure_projection(entity: str, measure: str) -> dict:
    query_ref = f"{entity}.{measure}"
    return {
        "field": {
            "Measure": {
                "Expression": {"SourceRef": {"Entity": entity}},
                "Property": measure,
            }
        },
        "queryRef": query_ref,
        "nativeQueryRef": measure,
    }


def sort_definition(entity: str, measure: str) -> dict:
    return {
        "sort": [
            {
                "field": {
                    "Measure": {
                        "Expression": {"SourceRef": {"Entity": entity}},
                        "Property": measure,
                    }
                },
                "direction": "Descending",
            }
        ]
    }


def visual_title(title: str) -> dict:
    value = json.dumps(title, ensure_ascii=False)
    return {
        "title": [
            {
                "properties": {
                    "show": {"expr": {"Literal": {"Value": "true"}}},
                    "text": {"expr": {"Literal": {"Value": f"'{value[1:-1]}'"}}},
                }
            }
        ]
    }


def build_visual(
    name: str,
    title: str,
    visual_type: str,
    query_state: dict,
    *,
    x: int,
    y: int,
    width: int,
    height: int,
    z: int,
    sort: dict | None = None,
) -> tuple[str, dict]:
    identifier = visual_id(name)
    query: dict = {"queryState": query_state}
    if sort:
        query["sortDefinition"] = sort
    visual = {
        "$schema": VISUAL_SCHEMA,
        "name": identifier,
        "position": {
            "x": x,
            "y": y,
            "z": z,
            "height": height,
            "width": width,
            "tabOrder": z,
        },
        "visual": {
            "visualType": visual_type,
            "query": query,
            "visualContainerObjects": visual_title(title),
            "drillFilterOtherVisuals": True,
        },
    }
    return identifier, visual


def visuals() -> list[tuple[str, dict]]:
    result = []
    result.append(
        build_visual(
            "orders-card",
            "受注件数",
            "cardVisual",
            {"Data": {"projections": [measure_projection("FactSalesOrder", "受注件数")]}},
            x=24,
            y=24,
            width=270,
            height=120,
            z=1000,
        )
    )
    result.append(
        build_visual(
            "customer-card",
            "顧客数",
            "cardVisual",
            {"Data": {"projections": [measure_projection("DimCustomer", "顧客数")]}},
            x=316,
            y=24,
            width=270,
            height=120,
            z=2000,
        )
    )
    result.append(
        build_visual(
            "revenue-card",
            "受注額 JPY",
            "cardVisual",
            {"Data": {"projections": [measure_projection("FactSalesOrder", "受注額 JPY")]}},
            x=608,
            y=24,
            width=270,
            height=120,
            z=3000,
        )
    )
    result.append(
        build_visual(
            "sales-note-card",
            "売上高 JPY",
            "cardVisual",
            {"Data": {"projections": [measure_projection("FactSalesOrderLine", "売上高 JPY")]}},
            x=900,
            y=24,
            width=356,
            height=120,
            z=4000,
        )
    )
    result.append(
        build_visual(
            "demo-fx-note",
            "デモ換算",
            "cardVisual",
            {"Data": {"projections": [measure_projection("FactSalesOrder", "デモ値注記")]}},
            x=24,
            y=154,
            width=1232,
            height=58,
            z=4500,
        )
    )
    result.append(
        build_visual(
            "region-sales-bar",
            "地域別受注額",
            "barChart",
            {
                "Category": {"projections": [column_projection("DimAddress", "RegionJa")]},
                "Y": {"projections": [measure_projection("FactSalesOrder", "受注額 JPY")]},
            },
            x=24,
            y=232,
            width=596,
            height=228,
            z=5000,
            sort=sort_definition("FactSalesOrder", "受注額 JPY"),
        )
    )
    result.append(
        build_visual(
            "product-sales-bar",
            "製品別売上",
            "barChart",
            {
                "Category": {"projections": [column_projection("DimProduct", "ProductNameJa")]},
                "Y": {"projections": [measure_projection("FactSalesOrderLine", "売上高 JPY")]},
            },
            x=640,
            y=232,
            width=616,
            height=228,
            z=6000,
            sort=sort_definition("FactSalesOrderLine", "売上高 JPY"),
        )
    )
    result.append(
        build_visual(
            "order-trend-line",
            "受注額の推移",
            "lineChart",
            {
                "Category": {"projections": [column_projection("FactSalesOrder", "OrderDate")]},
                "Y": {"projections": [measure_projection("FactSalesOrder", "受注額 JPY")]},
            },
            x=24,
            y=480,
            width=400,
            height=230,
            z=7000,
        )
    )
    result.append(
        build_visual(
            "order-status-bar",
            "受注状態別件数",
            "barChart",
            {
                "Category": {"projections": [column_projection("FactSalesOrder", "OrderStatusJa")]},
                "Y": {"projections": [measure_projection("FactSalesOrder", "受注件数")]},
            },
            x=444,
            y=480,
            width=400,
            height=230,
            z=8000,
            sort=sort_definition("FactSalesOrder", "受注件数"),
        )
    )
    result.append(
        build_visual(
            "customer-sales-table",
            "上位顧客",
            "tableEx",
            {
                "Values": {
                    "projections": [
                        column_projection("DimCustomer", "CompanyNameJa"),
                        column_projection("DimCustomer", "CustomerNameJa"),
                        measure_projection("FactSalesOrder", "受注額 JPY"),
                        measure_projection("FactSalesOrder", "受注件数"),
                    ]
                }
            },
            x=864,
            y=480,
            width=392,
            height=230,
            z=9000,
            sort=sort_definition("FactSalesOrder", "受注額 JPY"),
        )
    )
    return result


def add_visuals(base_definition: dict) -> dict:
    payload = json.loads(json.dumps(base_definition, ensure_ascii=False))
    parts = payload["definition"]["parts"]
    page_paths = [part["path"] for part in parts if part["path"].endswith("/page.json")]
    if len(page_paths) != 1:
        raise ValueError(f"expected exactly one report page, found {len(page_paths)}")
    page_path = page_paths[0]
    page_dir = str(Path(page_path).parent).replace("\\", "/")

    page_part = next(part for part in parts if part["path"] == page_path)
    page = json.loads(base64.b64decode(page_part["payload"]))
    page["displayName"] = "ERP 売上概要"
    page["height"] = 740
    page_part["payload"] = base64.b64encode(
        (json.dumps(page, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    ).decode("ascii")

    parts = [
        part
        for part in parts
        if "/visuals/" not in part["path"] and not part["path"].endswith("/mobile.json")
    ]
    for identifier, visual in visuals():
        parts.append(
            {
                "path": f"{page_dir}/visuals/{identifier}/visual.json",
                "payload": base64.b64encode(
                    (json.dumps(visual, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                ).decode("ascii"),
                "payloadType": "InlineBase64",
            }
        )
    payload["definition"]["parts"] = parts
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    base = json.loads(Path(args.base).read_text(encoding="utf-8"))
    output = add_visuals(base)
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": "generated",
                "visualCount": len(visuals()),
                "partCount": len(output["definition"]["parts"]),
                "out": str(path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
