"""
Tests for synthetic historical kirana sales generation and SQLite seeding (Step 11).
"""

import csv
from datetime import date
from pathlib import Path
import sys
import tempfile
import unittest

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src import business_rules as br
from src import database as db
from src import generate_historical_data as gen


class TestHistoricalDataGenerator(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_hist.db"
        self.csv_path = Path(self.temp_dir.name) / "historical_sales.csv"
        db.init_db(self.db_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_generate_is_reproducible_and_valid(self):
        bills_a, start_a, end_a = gen.generate_historical_bills(
            num_days=30,
            end_date=date(2026, 12, 17),
            seed=42,
        )
        bills_b, start_b, end_b = gen.generate_historical_bills(
            num_days=30,
            end_date=date(2026, 12, 17),
            seed=42,
        )
        self.assertEqual((start_a, end_a), ("2026-11-18", "2026-12-17"))
        self.assertEqual((start_a, end_a), (start_b, end_b))
        self.assertEqual(bills_a, bills_b)
        self.assertGreater(len(bills_a), 50)

        for bill in bills_a:
            self.assertEqual(bill["data_source"], "synthetic_seed")
            self.assertTrue(bill["bill_number"].startswith("HIST-"))
            for item in bill["transactions"]:
                check = br.validate_product_business_rule(item["Product_Confirmed"], item["Unit"])
                self.assertTrue(check["Is_Business_Valid"], msg=check["Business_Errors"])
                self.assertGreater(item["Quantity"], 0)
                self.assertGreater(item["Price"], 0)

    def test_seeding_preserves_ocr_bills_and_exports_csv(self):
        ocr_bill = [
            {
                "Product": "Rice",
                "Product_Confirmed": "Rice",
                "Quantity": 2.0,
                "Unit": "kg",
                "Price": 120.0,
                "Review_Status": "Reviewed",
                "Product_Approval_Status": "Automatically Approved",
                "Ready_For_Storage": True,
            }
        ]
        db.save_bill_transactions(
            ocr_bill,
            bill_date="2025-12-01",
            bill_number="3",
            data_source="ocr",
            db_path=self.db_path,
        )

        first = gen.seed_historical_sales(
            num_days=60,
            end_date=date(2026, 12, 17),
            seed=42,
            csv_path=self.csv_path,
            db_path=self.db_path,
        )
        self.assertGreater(first["bills_saved"], 100)
        self.assertGreater(first["transactions_saved"], 200)
        self.assertTrue(self.csv_path.is_file())

        # Re-seeding should replace synthetic_seed only and leave OCR bill untouched
        second = gen.seed_historical_sales(
            num_days=60,
            end_date=date(2026, 12, 17),
            seed=42,
            csv_path=self.csv_path,
            db_path=self.db_path,
        )
        self.assertEqual(second["deleted_old_seed_bills"], first["bills_saved"])
        self.assertEqual(second["bills_saved"], first["bills_saved"])

        ocr_rows = db.fetch_transactions(self.db_path, data_source="ocr")
        self.assertEqual(len(ocr_rows), 1)
        self.assertEqual(ocr_rows[0]["bill_number"], "3")

        synth_rows = db.fetch_transactions(self.db_path, data_source="synthetic_seed")
        self.assertEqual(len(synth_rows), second["transactions_saved"])
        seen_products = {r["product_name"] for r in synth_rows}
        self.assertEqual(seen_products, set(gen.PRODUCT_PROFILES.keys()))

        with self.csv_path.open("r", encoding="utf-8") as handle:
            reader = list(csv.DictReader(handle))
        self.assertEqual(len(reader), second["transactions_saved"])
        self.assertIn("base_quantity", reader[0])
        self.assertIn("unit_price", reader[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
