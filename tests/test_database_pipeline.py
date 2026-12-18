"""
Tests for Smart Hisaab SQLite persistence, duplicate protection,
product registration integration, and bill metadata extraction.
"""

from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src import business_rules as br
from src import database as db

try:
    from src import ocr_pipeline as pipeline
    HAS_PIPELINE_DEPS = True
except ImportError:
    pipeline = None
    HAS_PIPELINE_DEPS = False


def _make_ready_item(product="Rice", qty=2.0, unit="kg", price=120.0):
    return {
        "Product": product,
        "Product_Confirmed": product,
        "Quantity": qty,
        "Unit": unit,
        "Price": price,
        "Review_Status": "Reviewed",
        "Product_Approval_Status": "Automatically Approved",
        "Is_Valid": True,
        "Is_Business_Valid": True,
        "Ready_For_Storage": True,
        "Storage_Block_Reason": [],
    }


class TestDatabaseAndRules(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_smart_hisaab.db"
        db.init_db(self.db_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_bill_number_and_historical_date_saved(self):
        items = [_make_ready_item("Rice", 2.0, "kg", 120.0)]
        summary = db.save_bill_transactions(
            items,
            source_image="bill_jan.png",
            bill_date="2026-01-15",
            bill_number="INV-101",
            db_path=self.db_path,
        )

        self.assertFalse(summary["is_duplicate"])
        self.assertEqual(summary["saved_count"], 1)
        self.assertEqual(summary["bill_number"], "INV-101")
        self.assertEqual(summary["bill_date"], "2026-01-15")

        bills = db.fetch_bills_summary(self.db_path)
        self.assertEqual(len(bills), 1)
        self.assertEqual(bills[0]["bill_number"], "INV-101")
        self.assertEqual(bills[0]["bill_date"], "2026-01-15")

        txns = db.fetch_transactions(self.db_path)
        self.assertEqual(len(txns), 1)
        self.assertEqual(txns[0]["bill_number"], "INV-101")
        self.assertEqual(txns[0]["bill_date"], "2026-01-15")

    def test_duplicate_blocked_by_bill_number_and_date(self):
        first = db.save_bill_transactions(
            [_make_ready_item("Rice", 2.0, "kg", 120.0)],
            bill_date="2026-02-10",
            bill_number="B-205",
            db_path=self.db_path,
        )
        self.assertFalse(first["is_duplicate"])

        second = db.save_bill_transactions(
            [_make_ready_item("Wheat", 1.0, "kg", 45.0)],
            bill_date="2026-02-10",
            bill_number="b-205",
            db_path=self.db_path,
        )
        self.assertTrue(second["is_duplicate"])
        self.assertEqual(second["saved_count"], 0)
        self.assertEqual(len(db.fetch_bills_summary(self.db_path)), 1)

    def test_duplicate_blocked_by_source_file_hash(self):
        img_file = Path(self.temp_dir.name) / "bill.png"
        img_file.write_bytes(b"fake-image-bytes-123")

        first = db.save_bill_transactions(
            [_make_ready_item("Sugar", 3.0, "kg", 135.0)],
            source_image="bill.png",
            source_path=img_file,
            bill_date="2026-03-01",
            db_path=self.db_path,
        )
        self.assertFalse(first["is_duplicate"])

        second = db.save_bill_transactions(
            [_make_ready_item("Sugar", 3.0, "kg", 135.0)],
            source_image="bill.png",
            source_path=img_file,
            bill_date="2026-03-02",
            db_path=self.db_path,
        )
        self.assertTrue(second["is_duplicate"])
        self.assertIn("source_hash", second["duplicate_reason"])

        early_match = db.find_duplicate_source_image(img_file, db_path=self.db_path)
        self.assertIsNotNone(early_match)
        self.assertEqual(early_match["bill_id"], first["bill_id"])

    def test_duplicate_blocked_by_bill_signature(self):
        items = [_make_ready_item("Milk", 1.0, "litre", 60.0)]
        first = db.save_bill_transactions(
            items,
            source_image="photo_a.png",
            bill_date="2026-04-05",
            db_path=self.db_path,
        )
        self.assertFalse(first["is_duplicate"])

        second = db.save_bill_transactions(
            items,
            source_image="photo_b.png",
            bill_date="2026-04-05",
            db_path=self.db_path,
        )
        self.assertTrue(second["is_duplicate"])
        self.assertIn("bill content", second["duplicate_reason"].lower())

    def test_migration_adds_missing_columns_to_legacy_bills_table(self):
        legacy_db = Path(self.temp_dir.name) / "legacy.db"
        with closing(sqlite3.connect(str(legacy_db))) as conn:
            conn.execute(
                """
                CREATE TABLE bills (
                    bill_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bill_date TEXT NOT NULL,
                    source_image TEXT,
                    total_items INTEGER NOT NULL DEFAULT 0,
                    total_amount REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            conn.commit()
        db.init_db(legacy_db)
        with db.get_connection(legacy_db) as conn:
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(bills);").fetchall()}
        self.assertTrue({"bill_number", "source_hash", "bill_signature"}.issubset(cols))

    def test_permanent_product_registration_and_rule_validation(self):
        saved_name, db_added = db.add_or_get_product("Paneer", ["kg", "g"], db_path=self.db_path)
        self.assertTrue(db_added)
        self.assertEqual(saved_name, "Paneer")

        rule_name, rule_added = br.register_product_rule(saved_name, ["kg", "g"])
        self.assertEqual(rule_name, "Paneer")
        self.assertTrue(rule_added)

        check = br.validate_product_business_rule("Paneer", "gms")
        self.assertTrue(check["Is_Business_Valid"])

        all_products = db.get_all_products(self.db_path)
        self.assertIn("Paneer", all_products)
        self.assertEqual(all_products["Paneer"], ["kg", "g"])

    def test_base_unit_conversion_and_derived_fields_stored(self):
        qty_kg, base_kg = br.convert_to_base_unit(500, "gms")
        self.assertEqual((qty_kg, base_kg), (0.5, "kg"))

        qty_ltr, base_ltr = br.convert_to_base_unit(250, "ml")
        self.assertEqual((qty_ltr, base_ltr), (0.25, "litre"))

        items = [
            _make_ready_item("Rice", 500.0, "g", 35.0),
            {**_make_ready_item("Milk", 2.0, "litre", 120.0), "Discount": 5.0},
        ]
        summary = db.save_bill_transactions(
            items,
            bill_date="2026-05-10",
            bill_number="INV-55",
            data_source="ocr",
            payment_mode="UPI",
            db_path=self.db_path,
        )
        self.assertEqual(summary["saved_count"], 2)

        txns = db.fetch_transactions(self.db_path, data_source="ocr")
        self.assertEqual(len(txns), 2)
        rice_row = next(r for r in txns if r["product_name"] == "Rice")
        self.assertEqual(rice_row["category"], "Grains & Pulses")
        self.assertEqual(rice_row["base_quantity"], 0.5)
        self.assertEqual(rice_row["base_unit"], "kg")
        self.assertEqual(rice_row["unit_price"], 0.07)
        self.assertEqual(rice_row["payment_mode"], "UPI")
        self.assertEqual(rice_row["data_source"], "ocr")

        milk_row = next(r for r in txns if r["product_name"] == "Milk")
        self.assertEqual(milk_row["category"], "Dairy")
        self.assertEqual(milk_row["unit_price"], 60.0)
        self.assertEqual(milk_row["discount"], 5.0)

    def test_legacy_db_migration_backfills_existing_rows_and_isolates_sources(self):
        legacy_db = Path(self.temp_dir.name) / "legacy_full.db"
        with closing(sqlite3.connect(str(legacy_db))) as conn:
            conn.execute(
                """
                CREATE TABLE products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    product_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    allowed_units TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE bills (
                    bill_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bill_number TEXT,
                    bill_date TEXT NOT NULL,
                    source_image TEXT,
                    source_hash TEXT,
                    bill_signature TEXT,
                    total_items INTEGER NOT NULL DEFAULT 0,
                    total_amount REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bill_id INTEGER NOT NULL,
                    product_name TEXT NOT NULL,
                    quantity REAL NOT NULL CHECK (quantity > 0),
                    unit TEXT NOT NULL,
                    price REAL NOT NULL CHECK (price > 0),
                    ocr_product TEXT,
                    review_status TEXT,
                    approval_status TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            conn.execute(
                "INSERT INTO bills (bill_number, bill_date, source_image, total_items, total_amount) VALUES ('3', '2025-12-01', 'sample_bill.png', 1, 120.0);"
            )
            conn.execute(
                "INSERT INTO transactions (bill_id, product_name, quantity, unit, price, ocr_product) VALUES (1, 'Rice', 2.0, 'kg', 120.0, 'Rice');"
            )
            conn.commit()

        db.save_bill_transactions(
            [_make_ready_item("Sugar", 1.0, "kg", 45.0)],
            bill_date="2025-12-02",
            bill_number="HIST-1",
            data_source="synthetic_seed",
            db_path=legacy_db,
        )

        ocr_rows = db.fetch_transactions(legacy_db, data_source="ocr")
        self.assertEqual(len(ocr_rows), 1)
        self.assertEqual(ocr_rows[0]["base_quantity"], 2.0)
        self.assertEqual(ocr_rows[0]["base_unit"], "kg")
        self.assertEqual(ocr_rows[0]["unit_price"], 60.0)
        self.assertEqual(ocr_rows[0]["category"], "Grains & Pulses")

        deleted = db.delete_bills_by_source("synthetic_seed", db_path=legacy_db)
        self.assertEqual(deleted, 1)
        self.assertEqual(len(db.fetch_transactions(legacy_db, data_source="synthetic_seed")), 0)
        self.assertEqual(len(db.fetch_transactions(legacy_db, data_source="ocr")), 1)


@unittest.skipUnless(HAS_PIPELINE_DEPS, "OCR pipeline dependencies not installed in this Python")
class TestPipelineIntegration(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_pipeline.db"
        db.init_db(self.db_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_extract_bill_metadata_reads_bill_number_and_date(self):
        sample_rows = [
            {"center_y": 20.0, "words": [(50.0, "SMART HISAAB", 0.99)]},
            {"center_y": 50.0, "words": [(30.0, "Bill No: INV-204", 0.95), (250.0, "Date: 17/08/2025", 0.94)]},
            {"center_y": 90.0, "words": [(30.0, "Item", 0.99), (150.0, "Qty", 0.99), (260.0, "Price", 0.99)]},
        ]
        meta = pipeline.extract_bill_metadata(sample_rows)
        self.assertEqual(meta["bill_number"], "INV-204")
        self.assertEqual(meta["bill_date"], "2025-08-17")

    def test_load_persisted_products_syncs_dictionary_and_rules(self):
        db.add_or_get_product("Jaggery", ["kg", "g"], db_path=self.db_path)
        pipeline.load_persisted_products(db_path=self.db_path)
        product, score, status = pipeline.classify_product_match("jaggery")
        self.assertEqual(product, "Jaggery")
        self.assertEqual(status, "Exact Match")
        self.assertTrue(br.check_unit_allowed("Jaggery", "kgs"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
