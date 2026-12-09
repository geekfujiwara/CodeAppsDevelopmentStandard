"""Build deterministic Japanese ERP demo CSVs from AdventureWorksLT exports."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable


class InputValidationError(ValueError):
    """The AdventureWorks input cannot produce a trustworthy demo data set."""


REQUIRED_COLUMNS: dict[str, set[str]] = {
    "SalesLT.Customer.csv": {
        "CustomerID",
        "FirstName",
        "LastName",
        "CompanyName",
        "SalesPerson",
        "EmailAddress",
        "Phone",
    },
    "SalesLT.Address.csv": {
        "AddressID",
        "AddressLine1",
        "City",
        "StateProvince",
        "CountryRegion",
        "PostalCode",
    },
    "SalesLT.ProductCategory.csv": {
        "ProductCategoryID",
        "ParentProductCategoryID",
        "Name",
    },
    "SalesLT.Product.csv": {
        "ProductID",
        "Name",
        "ProductNumber",
        "Color",
        "StandardCost",
        "ListPrice",
        "Size",
        "ProductCategoryID",
    },
    "SalesLT.SalesOrderHeader.csv": {
        "SalesOrderID",
        "OrderDate",
        "DueDate",
        "ShipDate",
        "Status",
        "OnlineOrderFlag",
        "SalesOrderNumber",
        "CustomerID",
        "ShipToAddressID",
        "BillToAddressID",
        "ShipMethod",
        "SubTotal",
        "TaxAmt",
        "Freight",
        "TotalDue",
    },
    "SalesLT.SalesOrderDetail.csv": {
        "SalesOrderID",
        "SalesOrderDetailID",
        "OrderQty",
        "ProductID",
        "UnitPrice",
        "UnitPriceDiscount",
        "LineTotal",
    },
}

CATEGORY_JA = {
    "Bikes": "自転車",
    "Mountain Bikes": "マウンテンバイク",
    "Road Bikes": "ロードバイク",
    "Touring Bikes": "ツーリングバイク",
    "Components": "部品",
    "Handlebars": "ハンドル",
    "Bottom Brackets": "ボトムブラケット",
    "Brakes": "ブレーキ",
    "Chains": "チェーン",
    "Cranksets": "クランク",
    "Derailleurs": "変速機",
    "Forks": "フォーク",
    "Headsets": "ヘッドセット",
    "Mountain Frames": "MTB フレーム",
    "Pedals": "ペダル",
    "Road Frames": "ロードフレーム",
    "Saddles": "サドル",
    "Touring Frames": "ツーリングフレーム",
    "Wheels": "ホイール",
    "Clothing": "ウェア",
    "Bib-Shorts": "ビブショーツ",
    "Caps": "キャップ",
    "Gloves": "グローブ",
    "Jerseys": "ジャージ",
    "Shorts": "ショーツ",
    "Socks": "ソックス",
    "Tights": "タイツ",
    "Vests": "ベスト",
    "Accessories": "アクセサリー",
    "Bike Racks": "キャリア",
    "Bottles and Cages": "ボトル・ケージ",
    "Cleaners": "クリーナー",
    "Fenders": "フェンダー",
    "Helmets": "ヘルメット",
    "Hydration Packs": "ハイドレーションバッグ",
    "Lights": "ライト",
    "Locks": "鍵",
    "Panniers": "パニアバッグ",
    "Pumps": "空気入れ",
    "Tires and Tubes": "タイヤ・チューブ",
}

COLOR_JA = {
    "": "不明",
    "Black": "黒",
    "Blue": "青",
    "Grey": "グレー",
    "Multi": "マルチ",
    "Red": "赤",
    "Silver": "シルバー",
    "White": "白",
    "Yellow": "黄",
}

STATUS_JA = {
    "1": "処理中",
    "2": "承認済み",
    "3": "滞留",
    "4": "却下",
    "5": "出荷済み",
    "6": "取消",
}

FAMILY_NAMES = ["佐藤", "鈴木", "高橋", "田中", "伊藤", "渡辺", "山本", "中村", "小林", "加藤", "吉田", "山田"]
GIVEN_NAMES = ["葵", "陽太", "美咲", "蓮", "結衣", "大輔", "さくら", "健太", "彩", "悠真", "凛", "拓也"]
COMPANY_NAMES = [
    "東都商会",
    "青空精機",
    "みずほテック",
    "未来物流",
    "中央サイクル",
    "桜機工",
    "北斗エンジニアリング",
    "ひかり産業",
]
PREFECTURES = ["東京都", "大阪府", "神奈川県", "愛知県", "福岡県", "北海道", "宮城県", "京都府"]
CITIES = ["中央区", "北区", "西区", "港区", "博多区", "青葉区", "千種区", "伏見区"]
DEMO_SEED = 20251209
DEMO_FX_RATE = Decimal("150")


def _read_rows(source_dir: Path) -> dict[str, list[dict[str, str]]]:
    if not source_dir.is_dir():
        raise InputValidationError(f"source directory does not exist: {source_dir}")
    tables: dict[str, list[dict[str, str]]] = {}
    for file_name, required in REQUIRED_COLUMNS.items():
        path = source_dir / file_name
        if not path.is_file():
            raise InputValidationError(f"missing required source file: {file_name}")
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames:
                raise InputValidationError(f"{file_name} has no header")
            missing = required - set(reader.fieldnames)
            if missing:
                raise InputValidationError(f"{file_name} is missing required columns: {', '.join(sorted(missing))}")
            rows = list(reader)
        if not rows:
            raise InputValidationError(f"{file_name} has no data rows")
        tables[file_name] = rows
    return tables


def _decimal(value: str, field: str, *, nonnegative: bool = True) -> Decimal:
    try:
        parsed = Decimal((value or "").strip())
    except InvalidOperation as error:
        raise InputValidationError(f"{field} is not a valid decimal: {value!r}") from error
    if not parsed.is_finite() or (nonnegative and parsed < 0):
        raise InputValidationError(f"{field} must be a finite non-negative number: {value!r}")
    return parsed


def _fx_rate(value: str | Decimal) -> Decimal:
    try:
        rate = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as error:
        raise InputValidationError(f"invalid FX rate: {value!r}") from error
    if not rate.is_finite() or rate <= 0:
        raise InputValidationError("fx_rate must be a finite value greater than zero")
    if rate != DEMO_FX_RATE:
        raise InputValidationError(
            f"this demo supports only the SQL/model/report contract FX rate {DEMO_FX_RATE}"
        )
    return rate


def _amount(value: Decimal, places: int = 4) -> str:
    quantum = Decimal(1).scaleb(-places)
    return format(value.quantize(quantum), "f")


def _plain_decimal(value: Decimal) -> str:
    normalized = value.normalize()
    return format(normalized, "f")


def _require_unique(rows: Iterable[dict[str, str]], columns: tuple[str, ...], table: str) -> None:
    seen: set[tuple[str, ...]] = set()
    for row in rows:
        key = tuple((row.get(column) or "").strip() for column in columns)
        if any(not item for item in key):
            raise InputValidationError(f"{table} has an empty key in {columns!r}")
        if key in seen:
            raise InputValidationError(f"{table} has duplicate key {key!r}")
        seen.add(key)


def _seeded_choice(seed: int, numeric_key: int, choices: list[str]) -> str:
    return choices[(numeric_key + seed) % len(choices)]


def _category_name(source_name: str) -> str:
    return CATEGORY_JA.get(source_name, "その他分類")


def _validate_references(tables: dict[str, list[dict[str, str]]]) -> list[dict[str, str]]:
    customers = tables["SalesLT.Customer.csv"]
    addresses = tables["SalesLT.Address.csv"]
    categories = tables["SalesLT.ProductCategory.csv"]
    products = tables["SalesLT.Product.csv"]
    headers = tables["SalesLT.SalesOrderHeader.csv"]
    lines = tables["SalesLT.SalesOrderDetail.csv"]

    _require_unique(customers, ("CustomerID",), "SalesLT.Customer")
    _require_unique(addresses, ("AddressID",), "SalesLT.Address")
    _require_unique(categories, ("ProductCategoryID",), "SalesLT.ProductCategory")
    _require_unique(products, ("ProductID",), "SalesLT.Product")
    _require_unique(headers, ("SalesOrderID",), "SalesLT.SalesOrderHeader")
    _require_unique(lines, ("SalesOrderID", "SalesOrderDetailID"), "SalesLT.SalesOrderDetail")

    customer_keys = {row["CustomerID"] for row in customers}
    address_keys = {row["AddressID"] for row in addresses}
    category_keys = {row["ProductCategoryID"] for row in categories}
    product_keys = {row["ProductID"] for row in products}
    order_keys = {row["SalesOrderID"] for row in headers}

    for row in products:
        _decimal(row["StandardCost"], "Product.StandardCost")
        _decimal(row["ListPrice"], "Product.ListPrice")
        if row["ProductCategoryID"] not in category_keys:
            raise InputValidationError(f"Product {row['ProductID']} references an unknown category")

    line_totals: dict[str, Decimal] = {}
    for row in lines:
        if row["SalesOrderID"] not in order_keys:
            raise InputValidationError(f"SalesOrderDetail references unknown order {row['SalesOrderID']}")
        if row["ProductID"] not in product_keys:
            raise InputValidationError(f"SalesOrderDetail references unknown product {row['ProductID']}")
        if _decimal(row["OrderQty"], "SalesOrderDetail.OrderQty") <= 0:
            raise InputValidationError(f"SalesOrderDetail {row['SalesOrderDetailID']} has non-positive quantity")
        line_total = _decimal(row["LineTotal"], "SalesOrderDetail.LineTotal")
        line_totals[row["SalesOrderID"]] = line_totals.get(row["SalesOrderID"], Decimal("0")) + line_total

    warnings = []
    for row in headers:
        if row["CustomerID"] not in customer_keys:
            raise InputValidationError(f"SalesOrderHeader references unknown customer {row['CustomerID']}")
        if row["ShipToAddressID"] not in address_keys or row["BillToAddressID"] not in address_keys:
            raise InputValidationError(f"SalesOrderHeader {row['SalesOrderID']} references an unknown address")
        subtotal = _decimal(row["SubTotal"], "SalesOrderHeader.SubTotal")
        _decimal(row["TaxAmt"], "SalesOrderHeader.TaxAmt")
        _decimal(row["Freight"], "SalesOrderHeader.Freight")
        _decimal(row["TotalDue"], "SalesOrderHeader.TotalDue")
        detail_total = line_totals.get(row["SalesOrderID"], Decimal("0"))
        if detail_total != subtotal:
            warnings.append(
                {
                    "type": "sourceSubtotalMismatch",
                    "salesOrderId": row["SalesOrderID"],
                    "sourceSubTotal": format(subtotal, "f"),
                    "detailLineTotal": format(detail_total, "f"),
                    "difference": format(subtotal - detail_total, "f"),
                }
            )
    return warnings


def _build_customer_rows(rows: list[dict[str, str]], seed: int) -> list[dict[str, str]]:
    output = []
    sorted_sales_people = sorted({row["SalesPerson"] or "" for row in rows})
    sales_person_sequence = {value: index + 1 for index, value in enumerate(sorted_sales_people)}
    for row in sorted(rows, key=lambda value: int(value["CustomerID"])):
        key = row["CustomerID"]
        numeric_key = int(key)
        family_name = _seeded_choice(seed, numeric_key, FAMILY_NAMES)
        given_name = GIVEN_NAMES[(numeric_key + (seed // 12)) % len(GIVEN_NAMES)]
        company_name = _seeded_choice(seed, numeric_key, COMPANY_NAMES)
        sales_person = row["SalesPerson"] or ""
        sales_person_name = FAMILY_NAMES[
            (sales_person_sequence[sales_person] - 1 + seed) % len(FAMILY_NAMES)
        ]
        output.append(
            {
                "CustomerKey": key,
                "CustomerNameJa": f"{family_name} {given_name}",
                "CustomerNameOriginal": " ".join(
                    part for part in (row["FirstName"].strip(), row["LastName"].strip()) if part
                )
                or "Unknown",
                "CompanyNameJa": f"{company_name}（デモ会社 {key}）",
                "CompanyNameOriginal": row["CompanyName"] or "Unknown",
                "SalesPersonNameJa": sales_person_name,
                "SalesPersonOriginal": sales_person or "Unknown",
                "EmailAddressDemo": f"customer-{key}@example.com",
                "PhoneNumberDemo": f"03-0000-{int(key) % 10000:04d}",
            }
        )
    return output


def _build_address_rows(rows: list[dict[str, str]], seed: int) -> list[dict[str, str]]:
    output = []
    for row in sorted(rows, key=lambda value: int(value["AddressID"])):
        key = row["AddressID"]
        numeric_key = int(key)
        prefecture = _seeded_choice(seed, numeric_key, PREFECTURES)
        city = _seeded_choice(seed, numeric_key, CITIES)
        block = ((numeric_key * 7) + ((seed * 7) % 90)) % 90 + 1
        building = ((numeric_key * 3) + ((seed * 3) % 20)) % 20 + 1
        output.append(
            {
                "AddressKey": key,
                "AddressLine1Ja": f"{prefecture}{city}示範町 {block}-{building}",
                "CityJa": city,
                "RegionJa": prefecture,
                "CountryRegionJa": "日本",
                "PostalCodeDemo": f"{(int(key) + 99) % 900 + 100}-{int(key) % 10000:04d}",
                "AddressOriginal": " ".join(
                    part
                    for part in (
                        row["AddressLine1"].strip(),
                        row["City"].strip(),
                        row["StateProvince"].strip(),
                        row["CountryRegion"].strip(),
                    )
                    if part
                ),
            }
        )
    return output


def _build_category_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    return [
        {
            "ProductCategoryKey": row["ProductCategoryID"],
            "ParentProductCategoryKey": row["ParentProductCategoryID"],
            "CategoryNameJa": _category_name(row["Name"]),
            "CategoryNameOriginal": row["Name"],
        }
        for row in sorted(rows, key=lambda value: int(value["ProductCategoryID"]))
    ]


def _build_product_rows(
    rows: list[dict[str, str]],
    categories: list[dict[str, str]],
    rate: Decimal,
) -> list[dict[str, str]]:
    categories_by_key = {row["ProductCategoryKey"]: row for row in categories}
    output = []
    for row in sorted(rows, key=lambda value: int(value["ProductID"])):
        category = categories_by_key[row["ProductCategoryID"]]
        standard_cost = _decimal(row["StandardCost"], "Product.StandardCost")
        list_price = _decimal(row["ListPrice"], "Product.ListPrice")
        output.append(
            {
                "ProductKey": row["ProductID"],
                "ProductNumber": row["ProductNumber"],
                "ProductNameJa": f"{category['CategoryNameJa']} {row['ProductNumber']}",
                "ProductNameOriginal": row["Name"],
                "ProductCategoryKey": row["ProductCategoryID"],
                "CategoryNameJa": category["CategoryNameJa"],
                "ColorNameJa": COLOR_JA.get(row["Color"], "その他色"),
                "ColorNameOriginal": row["Color"] or "Unknown",
                "SizeOriginal": row["Size"] or "",
                "StandardCostOriginal": _amount(standard_cost),
                "ListPriceOriginal": _amount(list_price),
                "StandardCostJPY": _amount(standard_cost * rate),
                "ListPriceJPY": _amount(list_price * rate),
            }
        )
    return output


def _build_order_rows(rows: list[dict[str, str]], rate: Decimal) -> list[dict[str, str]]:
    output = []
    for row in sorted(rows, key=lambda value: int(value["SalesOrderID"])):
        subtotal = _decimal(row["SubTotal"], "SalesOrderHeader.SubTotal")
        tax = _decimal(row["TaxAmt"], "SalesOrderHeader.TaxAmt")
        freight = _decimal(row["Freight"], "SalesOrderHeader.Freight")
        total = _decimal(row["TotalDue"], "SalesOrderHeader.TotalDue")
        output.append(
            {
                "SalesOrderKey": row["SalesOrderID"],
                "SalesOrderNumber": row["SalesOrderNumber"],
                "CustomerKey": row["CustomerID"],
                "ShipToAddressKey": row["ShipToAddressID"],
                "BillToAddressKey": row["BillToAddressID"],
                "OrderDate": row["OrderDate"],
                "DueDate": row["DueDate"],
                "ShipDate": row["ShipDate"],
                "OrderStatusJa": STATUS_JA.get(row["Status"], "不明"),
                "OrderStatusOriginal": row["Status"],
                "SalesChannelJa": "オンライン" if row["OnlineOrderFlag"] == "1" else "営業担当",
                "ShipMethodOriginal": row["ShipMethod"],
                "SubTotalOriginal": _amount(subtotal),
                "TaxAmountOriginal": _amount(tax),
                "FreightOriginal": _amount(freight),
                "TotalDueOriginal": _amount(total),
                "SubTotalJPY": _amount(subtotal * rate),
                "TaxAmountJPY": _amount(tax * rate),
                "FreightJPY": _amount(freight * rate),
                "TotalDueJPY": _amount(total * rate),
            }
        )
    return output


def _build_line_rows(rows: list[dict[str, str]], rate: Decimal) -> list[dict[str, str]]:
    output = []
    ordered = sorted(rows, key=lambda value: (int(value["SalesOrderID"]), int(value["SalesOrderDetailID"])))
    for row in ordered:
        unit_price = _decimal(row["UnitPrice"], "SalesOrderDetail.UnitPrice")
        discount = _decimal(row["UnitPriceDiscount"], "SalesOrderDetail.UnitPriceDiscount")
        line_total = _decimal(row["LineTotal"], "SalesOrderDetail.LineTotal")
        output.append(
            {
                "SalesOrderLineKey": f"{row['SalesOrderID']}-{row['SalesOrderDetailID']}",
                "SalesOrderKey": row["SalesOrderID"],
                "SalesOrderDetailKey": row["SalesOrderDetailID"],
                "ProductKey": row["ProductID"],
                "OrderQuantity": row["OrderQty"],
                "UnitPriceOriginal": _amount(unit_price, 4),
                "UnitPriceDiscountOriginal": _amount(discount, 4),
                "LineTotalOriginal": _amount(line_total, 6),
                "UnitPriceJPY": _amount(unit_price * rate),
                "LineTotalJPY": _amount(line_total * rate, 6),
            }
        )
    return output


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _replace_output(staging: Path, output_dir: Path) -> None:
    if output_dir.exists():
        marker = output_dir / "manifest.json"
        if not marker.is_file():
            raise InputValidationError(f"refusing to replace an unrecognized output directory: {output_dir}")
        shutil.rmtree(output_dir)
    staging.replace(output_dir)


def build_demo_data(
    source_dir: str | Path,
    output_dir: str | Path,
    *,
    fx_rate: str | Decimal = DEMO_FX_RATE,
    seed: int = DEMO_SEED,
) -> dict:
    """Validate AdventureWorksLT exports and build deterministic Japanese demo tables."""

    source_path = Path(source_dir).resolve()
    output_path = Path(output_dir).resolve()
    if seed != DEMO_SEED:
        raise InputValidationError(f"this demo mapping supports only seed {DEMO_SEED}")
    rate = _fx_rate(fx_rate)
    tables = _read_rows(source_path)
    source_warnings = _validate_references(tables)

    categories = _build_category_rows(tables["SalesLT.ProductCategory.csv"])
    output_tables = {
        "DimCustomer.csv": _build_customer_rows(tables["SalesLT.Customer.csv"], seed),
        "DimAddress.csv": _build_address_rows(tables["SalesLT.Address.csv"], seed),
        "DimProductCategory.csv": categories,
        "DimProduct.csv": _build_product_rows(tables["SalesLT.Product.csv"], categories, rate),
        "FactSalesOrder.csv": _build_order_rows(tables["SalesLT.SalesOrderHeader.csv"], rate),
        "FactSalesOrderLine.csv": _build_line_rows(tables["SalesLT.SalesOrderDetail.csv"], rate),
    }

    source_files = []
    for file_name in sorted(REQUIRED_COLUMNS):
        content = (source_path / file_name).read_bytes()
        source_files.append(
            {
                "name": file_name,
                "sha256": hashlib.sha256(content).hexdigest(),
                "rowCount": len(tables[file_name]),
            }
        )

    manifest = {
        "schemaVersion": "1.0",
        "source": "AdventureWorksLT SalesLT sample",
        "synthetic": True,
        "seed": seed,
        "fxRate": _plain_decimal(rate),
        "fxCurrency": "USD_TO_JPY_DEMO_ONLY",
        "sourceFiles": source_files,
        "sourceIntegrityWarnings": source_warnings,
        "outputTables": [
            {"name": name, "rowCount": len(rows)}
            for name, rows in sorted(output_tables.items())
        ],
        "notes": [
            "Original AdventureWorks keys and monetary totals are preserved for reconciliation.",
            "Japanese names, companies, addresses, email addresses, and telephone numbers are synthetic.",
            "The fixed FX rate is for demonstration only and is not a financial rate.",
        ],
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{output_path.name}-", dir=output_path.parent))
    try:
        for file_name, rows in output_tables.items():
            _write_csv(staging / file_name, rows)
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        _replace_output(staging, output_path)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise

    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--fx-rate", default=str(DEMO_FX_RATE))
    parser.add_argument("--seed", type=int, default=20251209)
    args = parser.parse_args(argv)
    try:
        manifest = build_demo_data(
            args.source_dir,
            args.out,
            fx_rate=args.fx_rate,
            seed=args.seed,
        )
    except (InputValidationError, OSError) as error:
        parser.exit(2, f"ERROR: {error}\n")
    print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
