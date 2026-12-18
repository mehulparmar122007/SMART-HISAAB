"""
Synthetic historical kirana sales dataset generator for Smart Hisaab (Step 11).

Generates 365 days of realistic multi-item shop bills tagged with
data_source='synthetic_seed' so development, EDA, and demand-forecasting
benchmarking never overwrite or mix with real OCR-scanned bills.
"""

import csv
from datetime import date, timedelta
from pathlib import Path
import random

try:
    from src.business_rules import (
        convert_to_base_unit,
        get_product_category,
        validate_product_business_rule,
    )
    from src.database import (
        delete_bills_by_source,
        fetch_transactions,
        save_bills_batch,
    )
except ImportError:
    from business_rules import (
        convert_to_base_unit,
        get_product_category,
        validate_product_business_rule,
    )
    from database import (
        delete_bills_by_source,
        fetch_transactions,
        save_bills_batch,
    )


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CSV_PATH = BASE_DIR / "data" / "processed" / "historical_sales.csv"

PAYMENT_MODES = ["UPI", "Cash", "Card"]
PAYMENT_WEIGHTS = [0.55, 0.38, 0.07]

# Each profile defines realistic base unit price (INR per base_unit),
# daily purchase frequency, pack options (qty, unit, weight), and demand multipliers.
PRODUCT_PROFILES = {
    "Rice": {
        "base_price": 62.0,
        "daily_prob": 0.62,
        "packs": [(1.0, "kg", 0.35), (2.0, "kg", 0.35), (5.0, "kg", 0.15), (500.0, "g", 0.15)],
        "weekend_mult": 1.35,
        "payday_mult": 1.30,
        "peak_months": {10, 11},
        "peak_mult": 1.25,
    },
    "Wheat": {
        "base_price": 44.0,
        "daily_prob": 0.55,
        "packs": [(1.0, "kg", 0.30), (2.0, "kg", 0.35), (5.0, "kg", 0.25), (500.0, "g", 0.10)],
        "weekend_mult": 1.30,
        "payday_mult": 1.35,
        "peak_months": {10, 11},
        "peak_mult": 1.20,
    },
    "Sugar": {
        "base_price": 46.0,
        "daily_prob": 0.50,
        "packs": [(500.0, "g", 0.30), (1.0, "kg", 0.50), (2.0, "kg", 0.20)],
        "weekend_mult": 1.25,
        "payday_mult": 1.20,
        "peak_months": {3, 10, 11},
        "peak_mult": 1.50,
    },
    "Milk": {
        "base_price": 60.0,
        "daily_prob": 0.88,
        "packs": [(500.0, "ml", 0.45), (1.0, "litre", 0.45), (2.0, "litre", 0.10)],
        "weekend_mult": 1.10,
        "payday_mult": 1.05,
        "peak_months": {4, 5, 6},
        "peak_mult": 1.18,
    },
    "Oil": {
        "base_price": 155.0,
        "daily_prob": 0.42,
        "packs": [(500.0, "ml", 0.30), (1.0, "litre", 0.55), (2.0, "litre", 0.15)],
        "weekend_mult": 1.25,
        "payday_mult": 1.45,
        "peak_months": {10, 11},
        "peak_mult": 1.40,
    },
    "Salt": {
        "base_price": 26.0,
        "daily_prob": 0.25,
        "packs": [(1.0, "kg", 0.85), (500.0, "g", 0.15)],
        "weekend_mult": 1.10,
        "payday_mult": 1.15,
        "peak_months": set(),
        "peak_mult": 1.0,
    },
    "Tea": {
        "base_price": 480.0,
        "daily_prob": 0.34,
        "packs": [(250.0, "g", 0.55), (500.0, "g", 0.35), (1.0, "kg", 0.10)],
        "weekend_mult": 1.15,
        "payday_mult": 1.25,
        "peak_months": {11, 12, 1, 2},
        "peak_mult": 1.25,
    },
    "Dal": {
        "base_price": 130.0,
        "daily_prob": 0.48,
        "packs": [(500.0, "g", 0.45), (1.0, "kg", 0.40), (2.0, "kg", 0.15)],
        "weekend_mult": 1.25,
        "payday_mult": 1.25,
        "peak_months": {10, 11},
        "peak_mult": 1.20,
    },
    "Biscuits": {
        "base_price": 20.0,
        "daily_prob": 0.68,
        "packs": [(1.0, "packet", 0.40), (2.0, "packet", 0.35), (3.0, "packet", 0.15), (2.0, "piece", 0.10)],
        "weekend_mult": 1.25,
        "payday_mult": 1.10,
        "peak_months": set(),
        "peak_mult": 1.0,
    },
    "Soap": {
        "base_price": 38.0,
        "daily_prob": 0.28,
        "packs": [(1.0, "piece", 0.45), (2.0, "piece", 0.30), (1.0, "packet", 0.25)],
        "weekend_mult": 1.15,
        "payday_mult": 1.35,
        "peak_months": set(),
        "peak_mult": 1.0,
    },
}


def _weighted_choice(rng, options):
    items = [(qty, unit) for qty, unit, _ in options]
    weights = [w for _, _, w in options]
    return rng.choices(items, weights=weights, k=1)[0]


def _day_multiplier(profile, current_date):
    multiplier = 1.0
    if current_date.weekday() in (5, 6):
        multiplier *= profile["weekend_mult"]
    if 1 <= current_date.day <= 7:
        multiplier *= profile["payday_mult"]
    if current_date.month in profile["peak_months"]:
        multiplier *= profile["peak_mult"]
    return multiplier


def _compute_item_price(rng, product_name, profile, qty, unit, day_index):
    base_qty, _ = convert_to_base_unit(qty, unit)
    # Mild upward annual inflation (~4%) + small random daily price noise (+/- 4%)
    inflation_factor = 1.0 + 0.04 * (day_index / 365.0)
    noise = rng.uniform(0.96, 1.04)

    if product_name == "Biscuits" and unit == "piece":
        effective_rate = 10.0
        raw_price = qty * effective_rate * inflation_factor * noise
    elif product_name == "Soap" and unit == "packet":
        effective_rate = 108.0
        raw_price = qty * effective_rate * inflation_factor * noise
    else:
        raw_price = base_qty * profile["base_price"] * inflation_factor * noise

    discount = 0.0
    if raw_price >= 200.0 and rng.random() < 0.20:
        discount = float(rng.choice([5.0, 10.0]))
        raw_price = max(raw_price - discount, 10.0)

    return round(raw_price, 2), discount


def generate_historical_bills(num_days=365, end_date=None, seed=42):
    """
    Generate realistic multi-item kirana bills over num_days ending at end_date.
    """

    if num_days <= 0:
        raise ValueError("num_days must be positive.")

    rng = random.Random(seed)
    resolved_end = end_date or (date.today() - timedelta(days=1))
    start_date = resolved_end - timedelta(days=num_days - 1)

    bills_payload = []

    for day_offset in range(num_days):
        current_date = start_date + timedelta(days=day_offset)

        # Simulate ~2% shop-closed / holiday days (creates realistic zero-sale gaps)
        if rng.random() < 0.02:
            continue

        # Daily customer bill count rises on weekends and payday week
        base_bills = 5
        if current_date.weekday() in (5, 6):
            base_bills += 2
        if 1 <= current_date.day <= 7:
            base_bills += 2
        bills_today = max(1, base_bills + rng.randint(-2, 2))

        for bill_seq in range(1, bills_today + 1):
            basket_items = []
            for product_name, profile in PRODUCT_PROFILES.items():
                mult = _day_multiplier(profile, current_date)
                prob = min(0.95, profile["daily_prob"] * 0.45 * mult)
                if rng.random() < prob:
                    qty, unit = _weighted_choice(rng, profile["packs"])
                    rule_check = validate_product_business_rule(product_name, unit)
                    if not rule_check["Is_Business_Valid"]:
                        continue

                    price, discount = _compute_item_price(
                        rng, product_name, profile, qty, unit, day_offset
                    )
                    basket_items.append(
                        {
                            "Product": product_name,
                            "Product_Confirmed": product_name,
                            "Category": get_product_category(product_name),
                            "Quantity": qty,
                            "Unit": unit,
                            "Price": price,
                            "Discount": discount,
                            "Review_Status": "Not required",
                            "Product_Approval_Status": "Automatically Approved",
                            "Is_Valid": True,
                            "Is_Business_Valid": True,
                            "Ready_For_Storage": True,
                        }
                    )

            # Ensure a bill has at least 1 item (Milk/Biscuits fallback)
            if not basket_items:
                fallback_name = rng.choice(["Milk", "Biscuits", "Rice"])
                profile = PRODUCT_PROFILES[fallback_name]
                qty, unit = _weighted_choice(rng, profile["packs"])
                price, discount = _compute_item_price(
                    rng, fallback_name, profile, qty, unit, day_offset
                )
                basket_items.append(
                    {
                        "Product": fallback_name,
                        "Product_Confirmed": fallback_name,
                        "Category": get_product_category(fallback_name),
                        "Quantity": qty,
                        "Unit": unit,
                        "Price": price,
                        "Discount": discount,
                        "Review_Status": "Not required",
                        "Product_Approval_Status": "Automatically Approved",
                        "Is_Valid": True,
                        "Is_Business_Valid": True,
                        "Ready_For_Storage": True,
                    }
                )

            payment_mode = rng.choices(PAYMENT_MODES, weights=PAYMENT_WEIGHTS, k=1)[0]
            bill_date_str = current_date.isoformat()
            bill_number = f"HIST-{current_date.strftime('%Y%m%d')}-{bill_seq:03d}"

            bills_payload.append(
                {
                    "bill_number": bill_number,
                    "bill_date": bill_date_str,
                    "source_image": "historical_seed",
                    "data_source": "synthetic_seed",
                    "payment_mode": payment_mode,
                    "transactions": basket_items,
                }
            )

    return bills_payload, start_date.isoformat(), resolved_end.isoformat()


def export_transactions_to_csv(csv_path, db_path=None, data_source="synthetic_seed"):
    """
    Export stored transactions for the requested data_source to a CSV snapshot.
    """

    rows = fetch_transactions(db_path=db_path, data_source=data_source)
    target = Path(csv_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    if not rows:
        return None

    fieldnames = list(rows[0].keys())
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    return target


def seed_historical_sales(
    num_days=365,
    end_date=None,
    seed=42,
    replace_existing_seed=True,
    export_csv=True,
    csv_path=DEFAULT_CSV_PATH,
    db_path=None,
):
    """
    Generate synthetic historical sales, insert safely into SQLite, and export CSV.
    Real 'ocr' bills in SQLite are preserved untouched.
    """

    bills_payload, start_str, end_str = generate_historical_bills(
        num_days=num_days,
        end_date=end_date,
        seed=seed,
    )

    deleted_old_seed = 0
    if replace_existing_seed:
        deleted_old_seed = delete_bills_by_source("synthetic_seed", db_path=db_path)

    batch_summary = save_bills_batch(bills_payload, db_path=db_path)

    exported_path = None
    if export_csv:
        exported_path = export_transactions_to_csv(
            csv_path=csv_path,
            db_path=db_path,
            data_source="synthetic_seed",
        )

    return {
        "start_date": start_str,
        "end_date": end_str,
        "num_days": num_days,
        "deleted_old_seed_bills": deleted_old_seed,
        "bills_saved": batch_summary["bills_saved"],
        "transactions_saved": batch_summary["transactions_saved"],
        "csv_path": str(exported_path) if exported_path else None,
    }


if __name__ == "__main__":
    summary = seed_historical_sales(num_days=365, seed=42)
    print("Historical Sales Seeding Complete:")
    for key, val in summary.items():
        print(f"  {key}: {val}")

    rows = fetch_transactions(data_source="synthetic_seed")
    ocr_rows = fetch_transactions(data_source="ocr")
    print(f"\nTotal synthetic rows in SQLite: {len(rows)}")
    print(f"Total real OCR rows preserved: {len(ocr_rows)}")
