from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
SKILL_DIR = ROOT / ".github" / "skills" / "fabric-iq-erp-demo"
SCRIPTS_DIR = SKILL_DIR / "scripts"
FIXTURE_DIR = SKILL_DIR / "tests" / "fixtures" / "minimal-adventureworks"
sys.path.insert(0, str(SCRIPTS_DIR))

from build_demo_data import InputValidationError, build_demo_data  # noqa: E402


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def directory_bytes(path: Path) -> dict[str, bytes]:
    return {
        item.relative_to(path).as_posix(): item.read_bytes()
        for item in sorted(path.rglob("*"))
        if item.is_file()
    }


class BuildDemoDataTests(unittest.TestCase):
    def test_reproducible_output_and_japanese_labels(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            first = temp_path / "first"
            second = temp_path / "second"

            build_demo_data(FIXTURE_DIR, first, fx_rate=Decimal("150"), seed=20251209)
            build_demo_data(FIXTURE_DIR, second, fx_rate=Decimal("150"), seed=20251209)

            self.assertEqual(directory_bytes(first), directory_bytes(second))
            customers = read_rows(first / "DimCustomer.csv")
            products = read_rows(first / "DimProduct.csv")
            addresses = read_rows(first / "DimAddress.csv")
            self.assertTrue(any(ord(character) > 127 for character in customers[0]["CustomerNameJa"]))
            self.assertEqual(customers[0]["CustomerNameJa"], "吉田 大輔")
            self.assertEqual(customers[0]["CompanyNameJa"], "みずほテック（デモ会社 1）")
            self.assertEqual(customers[0]["SalesPersonNameJa"], "加藤")
            self.assertEqual(addresses[0]["AddressLine1Ja"], "愛知県港区示範町 74-18")
            self.assertIn(products[0]["CategoryNameJa"], {"自転車", "マウンテンバイク"})
            manifest = json.loads((first / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["fxRate"], "150")
            self.assertTrue(manifest["synthetic"])
            self.assertEqual(manifest["sourceIntegrityWarnings"], [])

    def test_preserves_keys_counts_and_original_totals(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            build_demo_data(FIXTURE_DIR, output, fx_rate=Decimal("150"), seed=20251209)

            source_orders = read_rows(FIXTURE_DIR / "SalesLT.SalesOrderHeader.csv")
            output_orders = read_rows(output / "FactSalesOrder.csv")
            source_lines = read_rows(FIXTURE_DIR / "SalesLT.SalesOrderDetail.csv")
            output_lines = read_rows(output / "FactSalesOrderLine.csv")

            self.assertEqual(
                {row["SalesOrderID"] for row in source_orders},
                {row["SalesOrderKey"] for row in output_orders},
            )
            self.assertEqual(len(source_lines), len(output_lines))
            self.assertEqual(
                sum(Decimal(row["TotalDue"]) for row in source_orders),
                sum(Decimal(row["TotalDueOriginal"]) for row in output_orders),
            )
            self.assertEqual(
                sum(Decimal(row["TotalDue"]) * 150 for row in source_orders),
                sum(Decimal(row["TotalDueJPY"]) for row in output_orders),
            )
            self.assertEqual(
                max(-x.as_tuple().exponent for x in (Decimal(row["TotalDueOriginal"]) for row in output_orders)),
                4,
            )

    def test_missing_required_column_fails_before_output(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            source = temp_path / "source"
            source.mkdir()
            for item in FIXTURE_DIR.iterdir():
                target = source / item.name
                target.write_bytes(item.read_bytes())
            rows = read_rows(source / "SalesLT.Customer.csv")
            fieldnames = [name for name in rows[0] if name != "CompanyName"]
            with (source / "SalesLT.Customer.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fieldnames)
                writer.writeheader()
                for row in rows:
                    writer.writerow({name: row[name] for name in fieldnames})

            output = temp_path / "output"
            with self.assertRaises(InputValidationError):
                build_demo_data(source, output, fx_rate=Decimal("150"), seed=20251209)
            self.assertFalse(output.exists())

    def test_invalid_fx_rate_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            with self.assertRaises(InputValidationError):
                build_demo_data(FIXTURE_DIR, output, fx_rate=Decimal("0"), seed=20251209)
            with self.assertRaises(InputValidationError):
                build_demo_data(FIXTURE_DIR, output, fx_rate=Decimal("NaN"), seed=20251209)
            with self.assertRaises(InputValidationError):
                build_demo_data(FIXTURE_DIR, output, fx_rate=Decimal("149.5"), seed=20251209)
            with self.assertRaises(InputValidationError):
                build_demo_data(FIXTURE_DIR, output, fx_rate="not-a-rate", seed=20251209)
            self.assertFalse(output.exists())

    def test_sql_contract_seed_is_fixed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            with self.assertRaises(InputValidationError):
                build_demo_data(FIXTURE_DIR, output, fx_rate=Decimal("150"), seed=1)
            self.assertFalse(output.exists())

    def test_source_subtotal_mismatch_is_preserved_as_warning(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            source = temp_path / "source"
            source.mkdir()
            for item in FIXTURE_DIR.iterdir():
                (source / item.name).write_bytes(item.read_bytes())
            rows = read_rows(source / "SalesLT.SalesOrderHeader.csv")
            rows[0]["SubTotal"] = "2000.0001"
            with (source / "SalesLT.SalesOrderHeader.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            output = temp_path / "output"
            manifest = build_demo_data(source, output, fx_rate=Decimal("150"), seed=20251209)
            self.assertEqual(manifest["sourceIntegrityWarnings"][0]["type"], "sourceSubtotalMismatch")
            self.assertTrue((output / "FactSalesOrder.csv").is_file())


if __name__ == "__main__":
    unittest.main()
