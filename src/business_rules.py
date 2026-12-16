
# Product Business Rules Catalogue

PRODUCT_BUSINESS_RULES = {
    "Rice": {
        "allowed_units": ["kg", "g"]
    },
    "Wheat": {
        "allowed_units": ["kg", "g"]
    },
    "Sugar": {
        "allowed_units": ["kg", "g"]
    },
    "Milk": {
        "allowed_units": ["litre", "ml"]
    },
    "Oil": {
        "allowed_units": ["litre", "ml"]
    },
    "Salt": {
        "allowed_units": ["kg", "g"]
    },
    "Tea": {
        "allowed_units": ["kg", "g"]
    },
    "Dal": {
        "allowed_units": ["kg", "g"]
    },
    "Biscuits": {
        "allowed_units": ["piece", "packet"]
    },
    "Soap": {
        "allowed_units": ["piece", "packet"]
    }
}




UNIT_ALIASES = {
    "kg": "kg",
    "kgs": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "g": "g",
    "gm": "g",
    "gms": "g",
    "gram": "g",
    "grams": "g",
    "l": "litre",
    "ltr": "litre",
    "ltrs": "litre",
    "liter": "litre",
    "liters": "litre",
    "litre": "litre",
    "litres": "litre",
    "ml": "ml",
    "mls": "ml",
    "millilitre": "ml",
    "millilitres": "ml",
    "milliliter": "ml",
    "milliliters": "ml",
    "pc": "piece",
    "pcs": "piece",
    "piece": "piece",
    "pieces": "piece",
    "no": "piece",
    "nos": "piece",
    "unit": "piece",
    "units": "piece",
    "pkt": "packet",
    "pkts": "packet",
    "pack": "packet",
    "packs": "packet",
    "packet": "packet",
    "packets": "packet",
}


def normalize_unit(unit):
    """
    Normalize common unit spellings and abbreviations to canonical unit names.
    """

    if not isinstance(unit, str):
        return None

    cleaned = " ".join(unit.split()).rstrip(".").casefold()
    if not cleaned:
        return None

    return UNIT_ALIASES.get(cleaned, cleaned)


def get_canonical_product_name(product_name):
    """
    Return the canonical product name from PRODUCT_BUSINESS_RULES, or None.
    """

    if not isinstance(product_name, str):
        return None

    cleaned = " ".join(product_name.split())
    if not cleaned:
        return None

    target = cleaned.casefold()
    for existing_product in PRODUCT_BUSINESS_RULES:
        if existing_product.casefold() == target:
            return existing_product

    return None


def check_product_exists(product_name):
    """
    Check whether a product exists in our business rules catalogue.
    """

    return get_canonical_product_name(product_name) is not None


def check_unit_allowed(product_name, unit):
    """
    Check whether a unit is allowed for a particular product.
    """

    canonical_product = get_canonical_product_name(product_name)
    if canonical_product is None:
        return False

    normalized_unit = normalize_unit(unit)
    if not normalized_unit:
        return False

    allowed_units = PRODUCT_BUSINESS_RULES[canonical_product]["allowed_units"]
    return normalized_unit in [
        allowed_unit.casefold() for allowed_unit in allowed_units
    ]


def validate_product_business_rule(product_name, unit):
    """
    Validate product existence and its allowed unit.
    """

    errors = []
    canonical_product = get_canonical_product_name(product_name)
    normalized_unit = normalize_unit(unit)

    if canonical_product is None:
        errors.append("Product not found in business rules catalogue")

    elif not check_unit_allowed(canonical_product, normalized_unit):
        errors.append(
            f"Unit '{normalized_unit or unit}' is not allowed for product '{canonical_product}'"
        )

    return {
        "Is_Business_Valid": len(errors) == 0,
        "Business_Errors": errors
    }
