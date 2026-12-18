"""
SQLite database layer for Smart Hisaab.

Stores validated shop bills, line-item transactions, and product catalogue rules
with duplicate-bill protection, derived unit normalization, and persistent products.
"""

from contextlib import contextmanager
from datetime import date
import hashlib
from pathlib import Path
import sqlite3

try:
    from src.business_rules import (
        PRODUCT_BUSINESS_RULES,
        convert_to_base_unit,
        get_product_category,
        normalize_unit,
    )
except ImportError:
    from business_rules import (
        PRODUCT_BUSINESS_RULES,
        convert_to_base_unit,
        get_product_category,
        normalize_unit,
    )


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "smart_hisaab.db"


# ==========================================
# 1. DATABASE CONNECTION & MIGRATION
# ==========================================

@contextmanager
def get_connection(db_path=None):
    """
    Open a SQLite connection, commit/rollback on exit, and always close it.
    """

    target_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    target_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(target_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_columns(conn, table_name, required_cols):
    """
    Add newer columns to an existing SQLite table without losing stored rows.
    """

    existing_cols = {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table_name});").fetchall()
    }
    for col_name, col_def in required_cols.items():
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def};")


def _backfill_derived_columns(conn):
    """
    Populate derived unit_price, base_quantity, base_unit, and category on legacy rows.
    """

    for product_name, rules in PRODUCT_BUSINESS_RULES.items():
        conn.execute(
            """
            UPDATE products
            SET category = ?
            WHERE product_name = ? COLLATE NOCASE
              AND (category IS NULL OR category = 'General');
            """,
            (rules.get("category", "General"), product_name),
        )

    rows = conn.execute(
        """
        SELECT id, product_name, quantity, unit, price, unit_price, base_quantity, base_unit, category
        FROM transactions
        WHERE unit_price IS NULL
           OR base_quantity IS NULL
           OR base_unit IS NULL
           OR category IS NULL
           OR category = 'General';
        """
    ).fetchall()

    for row in rows:
        qty = float(row["quantity"])
        price = float(row["price"])
        unit = normalize_unit(row["unit"]) or row["unit"]
        base_qty, base_unit = convert_to_base_unit(qty, unit)
        unit_price = round(price / qty, 2) if qty > 0 else None
        category = get_product_category(row["product_name"])

        conn.execute(
            """
            UPDATE transactions
            SET unit_price = COALESCE(unit_price, ?),
                base_quantity = COALESCE(base_quantity, ?),
                base_unit = COALESCE(base_unit, ?),
                category = CASE
                    WHEN category IS NULL OR category = 'General' THEN ?
                    ELSE category
                END
            WHERE id = ?;
            """,
            (unit_price, base_qty, base_unit, category, row["id"]),
        )


# ==========================================
# 2. INITIALIZE SCHEMA & DEFAULT PRODUCTS
# ==========================================

def init_db(db_path=None):
    """
    Create database tables if they do not exist, migrate columns, and seed defaults.
    """

    with get_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                allowed_units TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'General',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bills (
                bill_id INTEGER PRIMARY KEY AUTOINCREMENT,
                bill_number TEXT,
                bill_date TEXT NOT NULL,
                source_image TEXT,
                source_hash TEXT,
                bill_signature TEXT,
                data_source TEXT NOT NULL DEFAULT 'ocr',
                payment_mode TEXT,
                total_items INTEGER NOT NULL DEFAULT 0,
                total_amount REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bill_id INTEGER NOT NULL,
                product_name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'General',
                quantity REAL NOT NULL CHECK (quantity > 0),
                unit TEXT NOT NULL,
                base_quantity REAL,
                base_unit TEXT,
                price REAL NOT NULL CHECK (price > 0),
                unit_price REAL,
                discount REAL NOT NULL DEFAULT 0.0,
                ocr_product TEXT,
                review_status TEXT,
                approval_status TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (bill_id) REFERENCES bills(bill_id) ON DELETE CASCADE
            );
            """
        )

        _ensure_columns(
            conn,
            "products",
            {"category": "TEXT NOT NULL DEFAULT 'General'"},
        )
        _ensure_columns(
            conn,
            "bills",
            {
                "bill_number": "TEXT",
                "source_hash": "TEXT",
                "bill_signature": "TEXT",
                "data_source": "TEXT NOT NULL DEFAULT 'ocr'",
                "payment_mode": "TEXT",
            },
        )
        _ensure_columns(
            conn,
            "transactions",
            {
                "category": "TEXT NOT NULL DEFAULT 'General'",
                "base_quantity": "REAL",
                "base_unit": "TEXT",
                "unit_price": "REAL",
                "discount": "REAL NOT NULL DEFAULT 0.0",
            },
        )

        for product_name, rules in PRODUCT_BUSINESS_RULES.items():
            units_csv = ",".join(rules["allowed_units"])
            category = rules.get("category", "General")
            conn.execute(
                """
                INSERT OR IGNORE INTO products (product_name, allowed_units, category)
                VALUES (?, ?, ?);
                """,
                (product_name, units_csv, category),
            )

        _backfill_derived_columns(conn)


# ==========================================
# 3. HASHING & DUPLICATE DETECTION HELPERS
# ==========================================

def _clean_bill_number(bill_number):
    if bill_number is None:
        return None
    cleaned = " ".join(str(bill_number).split()).strip()
    return cleaned if cleaned else None


def compute_file_hash(file_path):
    """
    Compute SHA-256 hex digest of an image file if it exists on disk, else None.
    """

    if not file_path:
        return None

    path = Path(file_path)
    if not path.is_file():
        return None

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_bill_signature(bill_date, bill_number, ready_transactions):
    """
    Compute a deterministic SHA-256 fingerprint from bill metadata and ready line items.
    """

    normalized_items = sorted(
        (
            " ".join(str(item.get("Product_Confirmed") or item.get("Product") or "").split()).casefold(),
            round(float(item["Quantity"]), 6),
            str(item["Unit"]).strip().casefold(),
            round(float(item["Price"]), 2),
        )
        for item in ready_transactions
    )
    payload = "|".join([
        str(bill_date or ""),
        (_clean_bill_number(bill_number) or "").casefold(),
        repr(normalized_items),
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _find_duplicate_bill(
    conn,
    source_hash=None,
    bill_date=None,
    bill_number=None,
    bill_signature=None,
):
    """
    Return (existing_row, reason) if an identical bill already exists, else (None, None).
    """

    if source_hash:
        row = conn.execute(
            "SELECT bill_id, bill_number, bill_date FROM bills WHERE source_hash = ? LIMIT 1;",
            (source_hash,),
        ).fetchone()
        if row:
            return row, "Duplicate image file (matching source_hash)"

    if bill_number and bill_date:
        row = conn.execute(
            """
            SELECT bill_id, bill_number, bill_date
            FROM bills
            WHERE bill_number = ? COLLATE NOCASE AND bill_date = ?
            LIMIT 1;
            """,
            (bill_number, bill_date),
        ).fetchone()
        if row:
            return row, f"Duplicate bill number '{bill_number}' on {bill_date}"

    if bill_signature:
        row = conn.execute(
            "SELECT bill_id, bill_number, bill_date FROM bills WHERE bill_signature = ? LIMIT 1;",
            (bill_signature,),
        ).fetchone()
        if row:
            return row, "Duplicate bill content (matching items and date)"

    return None, None


def find_duplicate_source_image(source_path, db_path=None):
    """
    Check early (before OCR) whether an exact image file was already processed.
    Returns matching bill row dict if duplicate, else None.
    """

    source_hash = compute_file_hash(source_path)
    if not source_hash:
        return None

    init_db(db_path)
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT bill_id, bill_number, bill_date, source_image
            FROM bills
            WHERE source_hash = ?
            LIMIT 1;
            """,
            (source_hash,),
        ).fetchone()
    return dict(row) if row else None


# ==========================================
# 4. PRODUCT CATALOGUE HELPERS
# ==========================================

def add_or_get_product(product_name, allowed_units, category="General", db_path=None):
    """
    Insert a new product with allowed units and category, or return existing name.
    """

    cleaned_name = " ".join(str(product_name).split()) if product_name else ""
    if not cleaned_name:
        raise ValueError("Product name cannot be empty.")

    normalized_units = []
    for unit in allowed_units:
        norm = normalize_unit(unit)
        if norm and norm not in normalized_units:
            normalized_units.append(norm)

    if not normalized_units:
        raise ValueError("At least one valid allowed unit is required.")

    cleaned_category = " ".join(str(category or "General").split()) or "General"
    init_db(db_path)
    units_csv = ",".join(normalized_units)

    with get_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT product_name FROM products WHERE product_name = ? COLLATE NOCASE;",
            (cleaned_name,),
        ).fetchone()

        if existing:
            return existing["product_name"], False

        conn.execute(
            "INSERT INTO products (product_name, allowed_units, category) VALUES (?, ?, ?);",
            (cleaned_name, units_csv, cleaned_category),
        )
        return cleaned_name, True


def get_all_products(db_path=None):
    """
    Return a dictionary mapping product names to their allowed units list.
    """

    init_db(db_path)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT product_name, allowed_units FROM products ORDER BY product_name;"
        ).fetchall()

    return {
        row["product_name"]: [u.strip() for u in row["allowed_units"].split(",") if u.strip()]
        for row in rows
    }


def get_all_product_rules(db_path=None):
    """
    Return full product metadata including allowed units and category.
    """

    init_db(db_path)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT product_name, allowed_units, category FROM products ORDER BY product_name;"
        ).fetchall()

    return {
        row["product_name"]: {
            "allowed_units": [u.strip() for u in row["allowed_units"].split(",") if u.strip()],
            "category": row["category"] or "General",
        }
        for row in rows
    }


# ==========================================
# 5. SAVE VALIDATED TRANSACTIONS
# ==========================================

def _insert_bill_and_items(
    conn,
    ready_transactions,
    bill_date,
    bill_number,
    source_image,
    source_hash,
    bill_signature,
    data_source,
    payment_mode,
):
    """
    Insert one bill row and all its ready line items using an open connection.
    """

    total_items = len(ready_transactions)
    total_amount = round(sum(float(item["Price"]) for item in ready_transactions), 2)

    cursor = conn.execute(
        """
        INSERT INTO bills (
            bill_number,
            bill_date,
            source_image,
            source_hash,
            bill_signature,
            data_source,
            payment_mode,
            total_items,
            total_amount
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            bill_number,
            bill_date,
            source_image,
            source_hash,
            bill_signature,
            data_source,
            payment_mode,
            total_items,
            total_amount,
        ),
    )
    bill_id = cursor.lastrowid

    rows_to_insert = []
    for item in ready_transactions:
        product_name = item.get("Product_Confirmed") or item.get("Product")
        qty = float(item["Quantity"])
        unit = normalize_unit(str(item["Unit"])) or str(item["Unit"])
        price = float(item["Price"])
        base_qty, base_unit = convert_to_base_unit(qty, unit)
        unit_price = round(price / qty, 2)
        category = item.get("Category") or get_product_category(product_name)
        discount = float(item.get("Discount") or 0.0)

        rows_to_insert.append(
            (
                bill_id,
                product_name,
                category,
                qty,
                unit,
                base_qty,
                base_unit,
                price,
                unit_price,
                discount,
                item.get("Product"),
                item.get("Review_Status"),
                item.get("Product_Approval_Status"),
            )
        )

    conn.executemany(
        """
        INSERT INTO transactions (
            bill_id,
            product_name,
            category,
            quantity,
            unit,
            base_quantity,
            base_unit,
            price,
            unit_price,
            discount,
            ocr_product,
            review_status,
            approval_status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        rows_to_insert,
    )
    return bill_id, total_items


def save_bill_transactions(
    transactions,
    source_image=None,
    bill_date=None,
    bill_number=None,
    source_path=None,
    data_source="ocr",
    payment_mode=None,
    allow_duplicate=False,
    db_path=None,
):
    """
    Save only Ready_For_Storage transactions under a new bill record.
    Automatically computes unit_price, base_quantity, base_unit, and category.
    """

    init_db(db_path)

    resolved_date = bill_date or date.today().isoformat()
    cleaned_bill_number = _clean_bill_number(bill_number)
    cleaned_source = " ".join(str(data_source or "ocr").split()).lower() or "ocr"
    cleaned_payment = " ".join(str(payment_mode).split()) if payment_mode else None
    ready = []
    skipped_reasons = []

    for transaction in transactions:
        if transaction.get("Ready_For_Storage") is True:
            ready.append(transaction)
        else:
            skipped_reasons.append({
                "Product": transaction.get("Product_Confirmed") or transaction.get("Product"),
                "Reasons": transaction.get("Storage_Block_Reason") or ["Not marked Ready_For_Storage"],
            })

    if not ready:
        return {
            "bill_id": None,
            "bill_number": cleaned_bill_number,
            "bill_date": resolved_date,
            "data_source": cleaned_source,
            "saved_count": 0,
            "skipped_count": len(skipped_reasons),
            "is_duplicate": False,
            "duplicate_reason": None,
            "skipped_reasons": skipped_reasons,
        }

    hash_target = source_path or source_image
    source_hash = compute_file_hash(hash_target)
    bill_signature = compute_bill_signature(
        resolved_date,
        cleaned_bill_number,
        ready,
    )
    source_label = Path(source_image).name if source_image else (
        Path(source_path).name if source_path else None
    )

    with get_connection(db_path) as conn:
        if not allow_duplicate:
            existing, dup_reason = _find_duplicate_bill(
                conn,
                source_hash=source_hash,
                bill_date=resolved_date,
                bill_number=cleaned_bill_number,
                bill_signature=bill_signature,
            )
            if existing:
                return {
                    "bill_id": existing["bill_id"],
                    "bill_number": existing["bill_number"],
                    "bill_date": existing["bill_date"],
                    "data_source": cleaned_source,
                    "saved_count": 0,
                    "skipped_count": len(transactions),
                    "is_duplicate": True,
                    "duplicate_reason": dup_reason,
                    "skipped_reasons": skipped_reasons,
                }

        bill_id, total_items = _insert_bill_and_items(
            conn,
            ready_transactions=ready,
            bill_date=resolved_date,
            bill_number=cleaned_bill_number,
            source_image=source_label,
            source_hash=source_hash,
            bill_signature=bill_signature,
            data_source=cleaned_source,
            payment_mode=cleaned_payment,
        )

    return {
        "bill_id": bill_id,
        "bill_number": cleaned_bill_number,
        "bill_date": resolved_date,
        "data_source": cleaned_source,
        "saved_count": total_items,
        "skipped_count": len(skipped_reasons),
        "is_duplicate": False,
        "duplicate_reason": None,
        "skipped_reasons": skipped_reasons,
    }


def save_bills_batch(bills_payload, db_path=None):
    """
    Insert many pre-validated bills and line items in a single SQLite transaction.
    Useful for fast, atomic seeding of historical datasets.
    """

    init_db(db_path)
    if not bills_payload:
        return {"bills_saved": 0, "transactions_saved": 0}

    bills_saved = 0
    transactions_saved = 0

    with get_connection(db_path) as conn:
        for bill in bills_payload:
            ready = [
                item for item in bill.get("transactions", [])
                if item.get("Ready_For_Storage") is True
            ]
            if not ready:
                continue

            bill_date = bill.get("bill_date") or date.today().isoformat()
            bill_number = _clean_bill_number(bill.get("bill_number"))
            data_source = " ".join(str(bill.get("data_source") or "synthetic_seed").split()).lower()
            payment_mode = " ".join(str(bill["payment_mode"]).split()) if bill.get("payment_mode") else None
            source_image = bill.get("source_image") or data_source
            bill_signature = compute_bill_signature(bill_date, bill_number, ready)

            _, count = _insert_bill_and_items(
                conn,
                ready_transactions=ready,
                bill_date=bill_date,
                bill_number=bill_number,
                source_image=source_image,
                source_hash=None,
                bill_signature=bill_signature,
                data_source=data_source,
                payment_mode=payment_mode,
            )
            bills_saved += 1
            transactions_saved += count

    return {
        "bills_saved": bills_saved,
        "transactions_saved": transactions_saved,
    }


def delete_bills_by_source(data_source, db_path=None):
    """
    Remove all bills (and cascaded transactions) matching a given data_source
    (e.g., 'synthetic_seed') without touching real 'ocr' bills.
    """

    init_db(db_path)
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            "DELETE FROM bills WHERE data_source = ?;",
            (data_source,),
        )
        return cursor.rowcount


# ==========================================
# 6. QUERY TRANSACTIONS & BILLS
# ==========================================

def fetch_transactions(db_path=None, data_source=None):
    """
    Fetch stored transactions joined with bill metadata, optionally filtered by data_source.
    """

    init_db(db_path)
    query = """
        SELECT
            t.id,
            t.bill_id,
            b.bill_number,
            b.bill_date,
            b.data_source,
            b.payment_mode,
            b.source_image,
            t.product_name,
            t.category,
            t.quantity,
            t.unit,
            t.base_quantity,
            t.base_unit,
            t.price,
            t.unit_price,
            t.discount,
            t.ocr_product,
            t.review_status,
            t.approval_status,
            t.created_at
        FROM transactions t
        JOIN bills b ON t.bill_id = b.bill_id
    """
    params = ()
    if data_source is not None:
        query += " WHERE b.data_source = ?"
        params = (data_source,)
    query += " ORDER BY b.bill_date DESC, t.id ASC;"

    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()

    return [dict(row) for row in rows]


def fetch_transactions_df(db_path=None, data_source=None):
    """
    Fetch stored transactions as a Pandas DataFrame.
    """

    import pandas as pd

    columns = [
        "id",
        "bill_id",
        "bill_number",
        "bill_date",
        "data_source",
        "payment_mode",
        "source_image",
        "product_name",
        "category",
        "quantity",
        "unit",
        "base_quantity",
        "base_unit",
        "price",
        "unit_price",
        "discount",
        "ocr_product",
        "review_status",
        "approval_status",
        "created_at",
    ]
    records = fetch_transactions(db_path=db_path, data_source=data_source)
    if not records:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(records)


def fetch_bills_summary(db_path=None, data_source=None):
    """
    Fetch summary records for stored bills, optionally filtered by data_source.
    """

    init_db(db_path)
    query = """
        SELECT
            bill_id,
            bill_number,
            bill_date,
            data_source,
            payment_mode,
            source_image,
            total_items,
            total_amount,
            created_at
        FROM bills
    """
    params = ()
    if data_source is not None:
        query += " WHERE data_source = ?"
        params = (data_source,)
    query += " ORDER BY bill_date DESC, bill_id DESC;"

    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()

    return [dict(row) for row in rows]


if __name__ == "__main__":
    init_db()
    products = get_all_product_rules()
    bills = fetch_bills_summary()
    txns = fetch_transactions()

    print(f"Database initialized at: {DEFAULT_DB_PATH}")
    print(f"Seeded products ({len(products)}): {', '.join(products.keys())}")
    print(f"Stored bills: {len(bills)} | Stored transactions: {len(txns)}")
