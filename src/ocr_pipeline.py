
from datetime import date, datetime
import easyocr
from pathlib import Path
import math
import re
import pandas as pd

try:
    from src.preprocess import preprocess_image
except ImportError:
    from preprocess import preprocess_image

try:
    from src.product_dictionary import (
        classify_product_match,
        register_product,
        sync_products
    )
except ImportError:
    from product_dictionary import (
        classify_product_match,
        register_product,
        sync_products
    )

try:
    from src.business_rules import (
        validate_product_business_rule,
        normalize_unit,
        get_canonical_product_name,
        register_product_rule
    )
except ImportError:
    from business_rules import (
        validate_product_business_rule,
        normalize_unit,
        get_canonical_product_name,
        register_product_rule
    )

try:
    from src.database import (
        init_db,
        add_or_get_product,
        get_all_product_rules,
        find_duplicate_source_image,
        save_bill_transactions,
        fetch_transactions_df
    )
except ImportError:
    from database import (
        init_db,
        add_or_get_product,
        get_all_product_rules,
        find_duplicate_source_image,
        save_bill_transactions,
        fetch_transactions_df
    )


# ==========================================
# CONFIGURATION
# ==========================================

HEADER_ALIASES = {
    "product": {"item", "product", "particulars", "description"},
    "quantity": {"quantity", "qty"},
    "price": {"price", "amount", "total", "net amount"},
}

SUMMARY_LABELS = {"total", "grand total", "subtotal", "sub total"}

_reader = None


# ==========================================
# 1. INITIALIZE OCR READER
# ==========================================

def get_reader():

    global _reader

    if _reader is None:
        _reader = easyocr.Reader(['en'], gpu=False)

    return _reader


# ==========================================
# 2. EXTRACT TEXT USING OCR
# ==========================================

def extract_text(image_path):

    processed_image = preprocess_image(image_path)

    result = get_reader().readtext(
        processed_image,
        detail=1
    )

    return result


# ==========================================
# 3. GROUP DETECTED TEXT INTO ROWS
# ==========================================

def group_text_by_rows(result, y_threshold=25):

    detections = []

    for bbox, text, confidence in result:

        center_y = sum(point[1] for point in bbox) / 4
        center_x = sum(point[0] for point in bbox) / 4

        detections.append(
            (center_y, center_x, text, confidence)
        )

    detections.sort(key=lambda item: item[0])

    rows = []

    for center_y, center_x, text, confidence in detections:

        matched = False

        for row in rows:

            if abs(center_y - row["center_y"]) < y_threshold:

                row["words"].append(
                    (center_x, text, confidence)
                )

                matched = True
                break

        if not matched:

            rows.append({
                "center_y": center_y,
                "words": [(center_x, text, confidence)]
            })

    rows.sort(key=lambda row: row["center_y"])

    for row in rows:
        row["words"].sort(key=lambda item: item[0])

    return rows


# ==========================================
# 4. DETECT COLUMN BOUNDARIES
# ==========================================

def detect_column_boundaries(rows):

    for row in rows:

        header_positions = {}

        for x, text, confidence in row["words"]:

            normalized_text = text.lower().strip().rstrip(".:")

            for column, aliases in HEADER_ALIASES.items():

                if normalized_text in aliases:
                    header_positions[column] = x

        if len(header_positions) == 3:

            product_x = header_positions["product"]
            quantity_x = header_positions["quantity"]
            price_x = header_positions["price"]

            if product_x < quantity_x < price_x:

                return {
                    "boundary_1": (product_x + quantity_x) / 2,
                    "boundary_2": (quantity_x + price_x) / 2
                }

    raise ValueError(
        "Could not detect all three column headers."
    )


def parse_bill_date(raw_text):
    """
    Extract and validate a date string into ISO 'YYYY-MM-DD' format, or return None.
    """

    if not raw_text:
        return None

    text = " ".join(str(raw_text).split())
    candidates = re.findall(
        r"\b(?:\d{4}[/-]\d{1,2}[/-]\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4})\b",
        text,
    )
    if not candidates:
        candidates = [text]

    formats = (
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%d.%m.%y",
        "%d %b %Y",
        "%d %B %Y",
        "%d %b %y",
        "%d %B %y",
    )

    for candidate in candidates:
        for fmt in formats:
            try:
                return datetime.strptime(candidate, fmt).date().isoformat()
            except ValueError:
                continue

    return None


def _extract_bill_number_from_text(text):
    """
    Extract invoice/bill number from an OCR text line if present.
    """

    if not text:
        return None

    pattern = re.search(
        r"(?i)\b(?:bill|invoice|inv|receipt)\s*(?:no\.?|number|#|:)\s*[:.#-]?\s*([A-Za-z0-9][A-Za-z0-9/-]*)",
        text,
    )
    if pattern:
        return pattern.group(1).strip()

    return None


def extract_bill_metadata(rows):
    """
    Scan OCR rows for bill_number and bill_date.
    """

    bill_number = None
    bill_date = None

    for row in rows:
        line_text = " ".join(text for _, text, _ in row.get("words", []))
        if bill_number is None:
            bill_number = _extract_bill_number_from_text(line_text)
        if bill_date is None:
            bill_date = parse_bill_date(line_text)
        if bill_number and bill_date:
            break

    return {
        "bill_number": bill_number,
        "bill_date": bill_date,
    }


def prompt_bill_metadata(metadata):
    """
    Prompt in CLI for missing bill_date or bill_number without overwriting detected values.
    """

    bill_number = metadata.get("bill_number")
    bill_date = metadata.get("bill_date")

    print("\nDetected Bill Metadata:")
    print(f"Bill Number: {bill_number or 'Not detected'}")
    print(f"Bill Date: {bill_date or 'Not detected'}")

    if bill_date is None:
        today_str = date.today().isoformat()
        entered_date = input(
            f"Enter bill date (YYYY-MM-DD or DD/MM/YYYY, Enter for {today_str}): "
        ).strip()
        bill_date = parse_bill_date(entered_date) if entered_date else today_str
        if bill_date is None:
            print(f"Invalid date format. Using {today_str}.")
            bill_date = today_str

    if bill_number is None:
        entered_number = input(
            "Enter bill number (Enter to leave blank): "
        ).strip()
        bill_number = entered_number if entered_number else None

    return {
        "bill_number": bill_number,
        "bill_date": bill_date,
    }


def load_persisted_products(db_path=None):
    """
    Load saved products, allowed units, and categories from SQLite into memory.
    """

    persisted = get_all_product_rules(db_path=db_path)
    sync_products(persisted.keys())
    for product_name, details in persisted.items():
        register_product_rule(
            product_name,
            details["allowed_units"],
            category=details.get("category", "General"),
        )
    return persisted


# ==========================================
# 5. EXTRACT TRANSACTIONS
# ==========================================

def extract_transactions(rows, boundaries):

    transactions = []

    for row in rows:

        product = []
        quantity = []
        price = []

        product_confidence = []
        quantity_confidence = []
        price_confidence = []

        for x, text, confidence in row["words"]:

            if x < boundaries["boundary_1"]:

                product.append(text)
                product_confidence.append(confidence)

            elif x < boundaries["boundary_2"]:

                quantity.append(text)
                quantity_confidence.append(confidence)

            else:

                price.append(text)
                price_confidence.append(confidence)

        product = " ".join(product).strip()
        quantity = " ".join(quantity).strip()
        price = " ".join(price).strip()

        norm_product = product.lower().rstrip(".:")

        norm_quantity = quantity.lower().rstrip(".:")

        norm_price = price.lower().rstrip(".:")

        is_header_row = (
            norm_product in HEADER_ALIASES["product"]
            and (
                norm_quantity in HEADER_ALIASES["quantity"]
                or norm_price in HEADER_ALIASES["price"]
            )
        )

        is_summary_row = norm_product in SUMMARY_LABELS

        if is_header_row or is_summary_row:
            continue

        if product and quantity and price:

            confidence_scores = {
                "Product": min(product_confidence),
                "Quantity": min(quantity_confidence),
                "Price": min(price_confidence)
            }

            transactions.append({

                "Product": product,
                "Quantity": quantity,
                "Price": price,

                "OCR_Confidence": confidence_scores,

                "Needs_Review": (
                    min(confidence_scores.values()) < 0.80
                )

            })

    return transactions


# ==========================================
# 6. MATCH PRODUCTS WITH PRODUCT DICTIONARY
# ==========================================

def match_products(transactions):

    for transaction in transactions:

        ocr_product = transaction["Product"]

        suggested_product, score, status = classify_product_match(
            ocr_product
        )

        transaction["Suggested_Product"] = suggested_product

        transaction["Product_Match_Score"] = score

        transaction["Product_Match_Status"] = status

    return transactions


# ==========================================
# 7. CONFIRM SUGGESTED PRODUCTS
# ==========================================

def confirm_product_matches(transactions, db_path=None):

    for transaction in transactions:

        original_product = transaction["Product"]
        suggested_product = transaction["Suggested_Product"]
        status = transaction["Product_Match_Status"]

        # Case 1: Exact match
        if status == "Exact Match":

            transaction["Product_Confirmed"] = suggested_product
            transaction["Product_Approval_Status"] = "Automatically Approved"

        # Case 2: Strong or possible suggestion
        elif status in ["Strong Suggestion", "Possible Match"]:

            print("\n------------------------------")
            print("OCR Product:", original_product)
            print("Suggested Product:", suggested_product)
            print(
                "Similarity Score:",
                round(transaction["Product_Match_Score"], 2)
            )

            choice = input(
                "Accept suggestion? (y/n): "
            ).strip().lower()

            if choice == "y":

                transaction["Product_Confirmed"] = suggested_product
                transaction["Product_Approval_Status"] = "Manually Approved"

            else:

                transaction["Product_Confirmed"] = original_product
                transaction["Product_Approval_Status"] = "Needs Review"

        # Case 3: Unknown product
        else:

            print("\n------------------------------")
            print("Unknown Product:", original_product)

            choice = input(
                "Register this as a new product? (y/n): "
            ).strip().lower()

            if choice == "y":

                new_product = " ".join(
                    input("Enter the correct product name: ").split()
                )

                if new_product:

                    confirm = input(
                        f"Confirm registration of '{new_product}'? (y/n): "
                    ).strip().lower()

                    if confirm == "y":

                        units_raw = input(
                            "Enter allowed units comma-separated "
                            "(e.g. kg,g or piece,packet) [Enter for kg,g]: "
                        ).strip()
                        allowed_units = [
                            normalize_unit(u)
                            for u in units_raw.split(",")
                            if normalize_unit(u)
                        ] or ["kg", "g"]

                        registered_product, added = register_product(
                            new_product
                        )
                        register_product_rule(registered_product, allowed_units)
                        persisted_name, db_added = add_or_get_product(
                            registered_product,
                            allowed_units,
                            db_path=db_path,
                        )

                        transaction["Product_Confirmed"] = persisted_name
                        transaction["Product_Approval_Status"] = "Manually Approved"

                        if added or db_added:
                            print(
                                f"New product '{persisted_name}' saved permanently "
                                f"(allowed units: {', '.join(allowed_units)})."
                            )

                        else:
                            print("Product already exists in catalogue.")

                    else:

                        transaction["Product_Confirmed"] = original_product
                        transaction["Product_Approval_Status"] = "Needs Review"

                else:

                    transaction["Product_Confirmed"] = original_product
                    transaction["Product_Approval_Status"] = "Needs Review"

            else:

                transaction["Product_Confirmed"] = original_product
                transaction["Product_Approval_Status"] = "Needs Review"

    return transactions

# ==========================================
# 8. SEPARATE QUANTITY AND UNIT
# ==========================================

def _parse_quantity_unit(raw_value):
    """
    Parse a raw quantity string such as '2kg' or '1.5 L' into (float_qty, canonical_unit).
    """

    if isinstance(raw_value, (int, float)) and not isinstance(raw_value, bool):
        qty = float(raw_value)
        return (qty if math.isfinite(qty) else None), None

    if raw_value is None:
        return None, None

    match = re.match(
        r"^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z.]*)\s*$",
        str(raw_value)
    )
    if not match:
        return None, None

    qty = float(match.group(1))
    unit = normalize_unit(match.group(2))
    return qty, unit


def _parse_price(raw_value):
    """
    Parse a raw price string such as '₹120/-' or '1,250 Rs' into a finite float.
    """

    if isinstance(raw_value, (int, float)) and not isinstance(raw_value, bool):
        price = float(raw_value)
        return price if math.isfinite(price) else None

    if raw_value is None:
        return None

    cleaned_price = re.sub(
        r"(?i)^\s*(?:rs\.?|inr|₹)\s*",
        "",
        str(raw_value).strip()
    )
    cleaned_price = re.sub(
        r"(?i)\s*(?:/-|/=|rs\.?|inr)\s*$",
        "",
        cleaned_price
    )
    cleaned_price = cleaned_price.replace(",", "").strip()

    try:
        price = float(cleaned_price)
        return price if math.isfinite(price) else None
    except (TypeError, ValueError):
        return None


def separate_quantity_unit(transactions):

    for transaction in transactions:

        quantity_value = transaction.get("Quantity")

        if (
            isinstance(quantity_value, (int, float))
            and not isinstance(quantity_value, bool)
        ):

            transaction["Quantity"] = (
                float(quantity_value)
                if math.isfinite(float(quantity_value))
                else None
            )
            transaction["Unit"] = normalize_unit(transaction.get("Unit"))
            continue

        qty, unit = _parse_quantity_unit(quantity_value)
        transaction["Quantity"] = qty
        transaction["Unit"] = unit

    return transactions


# ==========================================
# 9. CONVERT PRICE INTO NUMERIC VALUE
# ==========================================

def convert_price(transactions):

    for transaction in transactions:

        transaction["Price"] = _parse_price(transaction.get("Price"))

    return transactions


# ==========================================
# 10. MANUAL REVIEW
# ==========================================

def manual_review_transactions(transactions, threshold=0.80):

    for transaction in transactions:

        confidence = transaction["OCR_Confidence"]

        has_parse_failure = (
            transaction.get("Quantity") is None
            or transaction.get("Unit") is None
            or transaction.get("Price") is None
        )

        needs_review = (
            any(
                score < threshold
                for score in confidence.values()
            )
            or has_parse_failure
            or transaction.get("Product_Approval_Status") == "Needs Review"
        )

        if not needs_review:

            transaction["Review_Status"] = "Not required"

            continue

        print("\n------------------------------")

        print("Reviewing:", transaction["Product"])

        # ==================================
        # 1. REVIEW PRODUCT
        # ==================================

        match_status = transaction.get("Product_Match_Status")
        approval_status = transaction.get("Product_Approval_Status")

        if (
            approval_status == "Needs Review"
            or (
                confidence["Product"] < threshold
                and match_status not in [
                    "Strong Suggestion",
                    "Possible Match"
                ]
            )
        ):

            current = (
                transaction.get("Product_Confirmed")
                or transaction["Product"]
            )

            print("\nProduct:", current)

            print(
                "Confidence:",
                f"{confidence['Product']:.2f}"
            )

            corrected = input(
                f"Enter corrected product name "
                f"(Enter to keep {current}): "
            )

            if corrected.strip():

                corrected_product = " ".join(corrected.split())

                matched_product, score, status = classify_product_match(
                    corrected_product
                )

                transaction["Product_Confirmed"] = corrected_product

                if status == "Exact Match":

                    transaction["Product_Confirmed"] = matched_product
                    transaction["Product_Approval_Status"] = (
                        "Manually Approved"
                    )

                elif status in ["Strong Suggestion", "Possible Match"]:

                    print(
                        f"Closest product: {matched_product} "
                        f"(Score: {round(score, 2)})"
                    )
                    accept = input(
                        "Accept suggestion? (y/n): "
                    ).strip().lower()

                    if accept == "y":
                        transaction["Product_Confirmed"] = matched_product
                        transaction["Product_Approval_Status"] = (
                            "Manually Approved"
                        )
                    else:
                        transaction["Product_Approval_Status"] = (
                            "Needs Review"
                        )

                else:

                    transaction["Product_Approval_Status"] = (
                        "Needs Review"
                    )

        # ==================================
        # 2. REVIEW QUANTITY AND UNIT
        # ==================================

        if (
            confidence["Quantity"] < threshold
            or transaction.get("Quantity") is None
            or transaction.get("Unit") is None
        ):

            current_quantity = transaction["Quantity"]

            current_unit = transaction["Unit"]

            print("\nQuantity:", current_quantity)

            print("Unit:", current_unit)

            print(
                "Confidence:",
                f"{confidence['Quantity']:.2f}"
            )

            corrected_quantity = input(
                f"Enter corrected quantity "
                f"(Enter to keep {current_quantity}): "
            )

            corrected_unit = input(
                f"Enter corrected unit "
                f"(Enter to keep {current_unit}): "
            )

            if corrected_quantity.strip():

                parsed_qty, parsed_unit = _parse_quantity_unit(
                    corrected_quantity
                )
                transaction["Quantity"] = parsed_qty
                if parsed_unit and not corrected_unit.strip():
                    transaction["Unit"] = parsed_unit

            if corrected_unit.strip():

                transaction["Unit"] = normalize_unit(corrected_unit)

        # ==================================
        # 3. REVIEW PRICE
        # ==================================

        if (
            confidence["Price"] < threshold
            or transaction.get("Price") is None
        ):

            current = transaction["Price"]

            print("\nPrice:", current)

            print(
                "Confidence:",
                f"{confidence['Price']:.2f}"
            )

            corrected = input(
                f"Enter corrected price "
                f"(Enter to keep {current}): "
            )

            if corrected.strip():

                transaction["Price"] = _parse_price(corrected)

        # ==================================
        # 4. UPDATE REVIEW STATUS
        # ==================================

        transaction["Review_Status"] = "Reviewed"

    return transactions

# ==========================================
# 11. VALIDATE TRANSACTIONS
# ==========================================

def validate_transactions(transactions):

    for transaction in transactions:

        errors = []

        product = (
            transaction.get("Product_Confirmed")
            or transaction.get("Product")
        )
        if isinstance(product, str):
            product = " ".join(product.split())
            canonical_product = get_canonical_product_name(product)
            if canonical_product:
                product = canonical_product
                if transaction.get("Product_Confirmed") is not None:
                    transaction["Product_Confirmed"] = canonical_product

        quantity = transaction.get("Quantity")

        price = transaction.get("Price")

        unit = normalize_unit(transaction.get("Unit"))
        if unit is not None:
            transaction["Unit"] = unit

        # Validate product
        if pd.isna(product) or not str(product).strip():

            errors.append("Missing product")

        # Validate quantity
        try:

            if isinstance(quantity, bool):
                raise ValueError("Boolean quantity is invalid")

            quantity = float(quantity)

            if not math.isfinite(quantity) or quantity <= 0:

                errors.append("Invalid quantity")

        except (TypeError, ValueError):

            errors.append("Invalid quantity")

        # Validate price
        try:

            if isinstance(price, bool):
                raise ValueError("Boolean price is invalid")

            price = float(price)

            if not math.isfinite(price) or price <= 0:

                errors.append("Invalid price")

        except (TypeError, ValueError):

            errors.append("Invalid price")

        # Validate unit
        if pd.isna(unit) or not str(unit).strip():

            errors.append("Missing unit")

        transaction["Errors"] = errors

        transaction["Is_Valid"] = len(errors) == 0

    return transactions




# ==========================================
# 12. BUSINESS RULE VALIDATION
# ==========================================

def validate_business_rules(transactions):

    for transaction in transactions:

        product = (
            transaction.get("Product_Confirmed")
            or transaction.get("Product")
        )

        unit = transaction.get("Unit")

        result = validate_product_business_rule(
            product,
            unit
        )

        transaction["Is_Business_Valid"] = (
            result["Is_Business_Valid"]
        )

        transaction["Business_Errors"] = (
            result["Business_Errors"]
        )

    return transactions




# ==========================================
# 13. MARK READY FOR STORAGE
# ==========================================

def mark_ready_for_storage(transactions):

    approved_statuses = {
        "Automatically Approved",
        "Manually Approved"
    }

    for transaction in transactions:

        reasons = []

        # Check 1: Basic validation
        if transaction.get("Is_Valid") is not True:

            reasons.append("Basic validation failed")

        # Check 2: Manual review
        if transaction.get("Review_Status") not in [
            "Reviewed",
            "Not required"
        ]:

            reasons.append("Manual review incomplete")

        # Check 3: Product approval
        if transaction.get("Product_Approval_Status") not in approved_statuses:

            reasons.append("Product not fully approved")

        # Check 4: Business validation
        if transaction.get("Is_Business_Valid") is not True:

            reasons.append("Business validation failed")

        # Final storage decision
        transaction["Storage_Block_Reason"] = reasons

        transaction["Ready_For_Storage"] = len(reasons) == 0

    return transactions



# ==========================================
# 13. MAIN EXECUTION
# ==========================================

if __name__ == "__main__":

    BASE_DIR = Path(__file__).resolve().parent.parent

    image_path = (
        BASE_DIR
        / "data"
        / "raw"
        / "sample_bill.png"
    )

    # Initialize SQLite and load any previously registered products
    init_db()
    load_persisted_products()

    # Early duplicate image check before running OCR & interactive prompts
    existing_bill = find_duplicate_source_image(image_path)
    if existing_bill:
        print(
            f"\nDuplicate image detected! Already saved as Bill ID {existing_bill['bill_id']} "
            f"(Bill No: {existing_bill['bill_number']}, Date: {existing_bill['bill_date']})."
        )
        raise SystemExit(0)

    # OCR extraction
    result = extract_text(image_path)

    # Group text into rows
    rows = group_text_by_rows(result)

    # Extract bill number & bill date
    bill_metadata = prompt_bill_metadata(extract_bill_metadata(rows))

    # Detect columns
    boundaries = detect_column_boundaries(rows)

    print("\nDetected Boundaries:")
    print(boundaries)

    # Extract transactions
    transactions = extract_transactions(rows, boundaries)

    # Match products
    transactions = match_products(transactions)

    print("\nProduct Matching Results:")

    for transaction in transactions:

        print(
            transaction["Product"],
            "->",
            transaction["Suggested_Product"],
            "| Score:",
            round(transaction["Product_Match_Score"], 2),
            "| Status:",
            transaction["Product_Match_Status"]
        )

    # Confirm product suggestions
    transactions = confirm_product_matches(transactions)

    # Separate quantity and unit
    transactions = separate_quantity_unit(transactions)

    # Convert price
    transactions = convert_price(transactions)

    # Manual review
    transactions = manual_review_transactions(transactions)

    # Validate transactions
# Basic validation
    transactions = validate_transactions(transactions)

    # Business rule validation
    transactions = validate_business_rules(transactions)

    # Final storage decision
    transactions = mark_ready_for_storage(transactions)
    df = pd.DataFrame(transactions)

    print("\nFinal Transaction Data:")

    print(df.to_string(index=False))

    # Save ready transactions to SQLite
    storage_summary = save_bill_transactions(
        transactions,
        source_image=image_path.name,
        bill_date=bill_metadata["bill_date"],
        bill_number=bill_metadata["bill_number"],
        source_path=image_path,
        data_source="ocr",
    )

    print("\nSQLite Storage Summary:")
    if storage_summary["is_duplicate"]:
        print(
            f"Duplicate bill blocked! Existing Bill ID: {storage_summary['bill_id']} "
            f"| Reason: {storage_summary['duplicate_reason']}"
        )
    else:
        print(
            f"Bill ID: {storage_summary['bill_id']} | "
            f"Bill No: {storage_summary['bill_number']} | "
            f"Date: {storage_summary['bill_date']} | "
            f"Saved: {storage_summary['saved_count']} | "
            f"Skipped: {storage_summary['skipped_count']}"
        )

    if storage_summary["skipped_reasons"]:
        print("Skipped details:", storage_summary["skipped_reasons"])

    stored_df = fetch_transactions_df()
    print("\nStored Transactions in SQLite:")
    print(stored_df.to_string(index=False))



# if __name__ == "__main__":

#     test_transactions = [
#         {
#             "Product": "Rice",
#             "Suggested_Product": "Rice",
#             "Product_Match_Score": 100,
#             "Product_Match_Status": "Exact Match"
#         },
#         {
#             "Product": "Rcie",
#             "Suggested_Product": "Rice",
#             "Product_Match_Score": 75,
#             "Product_Match_Status": "Possible Match"
#         },
#         {
#             "Product": "Suggar",
#             "Suggested_Product": "Sugar",
#             "Product_Match_Score": 90.91,
#             "Product_Match_Status": "Strong Suggestion"
#         },
#         {
#             "Product": "Basmati Rice",
#             "Suggested_Product": "Rice",
#             "Product_Match_Score": 50,
#             "Product_Match_Status": "Unknown"
#         }
#     ]

#     result = confirm_product_matches(test_transactions)

#     print("\nFinal Approval Results:")

#     for transaction in result:

#         print(
#             transaction["Product"],
#             "->",
#             transaction["Product_Confirmed"],
#             "|",
#             transaction["Product_Approval_Status"]
#         )
