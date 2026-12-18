
# Product dictionary for Smart Hisaab

from rapidfuzz import process, fuzz


# ==========================================
# 1. PRODUCT CATALOGUE
# ==========================================

PRODUCTS = [
    "Rice",
    "Wheat",
    "Sugar",
    "Milk",
    "Oil",
    "Salt",
    "Tea",
    "Dal",
    "Biscuits",
    "Soap"
]


# ==========================================
# 2. GET PRODUCT DICTIONARY
# ==========================================

def get_product_dictionary():

    return PRODUCTS


# ==========================================
# 3. FIND BEST MATCHING PRODUCT
# ==========================================

def find_best_product(ocr_product):

    if not isinstance(ocr_product, str) or not ocr_product.strip():
        return None, 0

    ocr_product = ocr_product.strip()

    # First check for an exact match ignoring letter case
    for existing_product in PRODUCTS:

        if existing_product.casefold() == ocr_product.casefold():

            return existing_product, 100.0

    # If exact match is not found, use fuzzy matching
    matches = process.extract(
        ocr_product,
        PRODUCTS,
        scorer=fuzz.ratio,
        processor=str.casefold,
        limit=1
    )

    if matches:

        best_match = matches[0]

        product_name = best_match[0]
        similarity_score = best_match[1]

        return product_name, similarity_score

    return None, 0


# ==========================================
# 4. REGISTER NEW PRODUCT
# ==========================================

def register_product(product_name):

    if not isinstance(product_name, str):
        return None, False

    product_name = product_name.strip()

    if not product_name:
        return None, False

    # Prevent duplicate products ignoring letter case
    for existing_product in PRODUCTS:

        if existing_product.casefold() == product_name.casefold():

            return existing_product, False

    # Add new product to current session catalogue
    PRODUCTS.append(product_name)

    return product_name, True


def sync_products(product_names):
    """
    Ensure a list of persisted product names are present in PRODUCTS.
    """

    for name in product_names:
        register_product(name)


# ==========================================
# 5. CLASSIFY PRODUCT MATCH
# ==========================================

def classify_product_match(ocr_product):

    product, score = find_best_product(ocr_product)

    if product is None:
        return None, score, "Unknown"

    if score == 100:

        status = "Exact Match"

    elif score >= 90:

        status = "Strong Suggestion"

    elif score >= 70:

        status = "Possible Match"

    else:

        status = "Unknown"

    return product, score, status


# ==========================================
# 6. TEST PRODUCT MATCHING
# ==========================================

if __name__ == "__main__":

    test_products = [
        "Rice",
        "RICE",
        "rice",
        "Rcie",
        "Suggar",
        "Xyzabc",
        "Basmati Rice"
    ]

    for test_product in test_products:

        product, score, status = classify_product_match(
            test_product
        )

        print("\nOCR Product:", test_product)
        print("Suggested Product:", product)
        print("Similarity Score:", round(score, 2))
        print("Match Status:", status)
