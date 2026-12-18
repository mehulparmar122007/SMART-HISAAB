
# Product Business Rules Catalogue

PRODUCT_BUSINESS_RULES = {
    "Rice": {
        "allowed_units": ["kg", "g"],
        "category": "Grains & Pulses"
    },
    "Wheat": {
        "allowed_units": ["kg", "g"],
        "category": "Grains & Pulses"
    },
    "Sugar": {
        "allowed_units": ["kg", "g"],
        "category": "Grocery Essentials"
    },
    "Milk": {
        "allowed_units": ["litre", "ml"],
        "category": "Dairy"
    },
    "Oil": {
        "allowed_units": ["litre", "ml"],
        "category": "Cooking Oil"
    },
    "Salt": {
        "allowed_units": ["kg", "g"],
        "category": "Grocery Essentials"
    },
    "Tea": {
        "allowed_units": ["kg", "g"],
        "category": "Beverages"
    },
    "Dal": {
        "allowed_units": ["kg", "g"],
        "category": "Grains & Pulses"
    },
    "Biscuits": {
        "allowed_units": ["piece", "packet"],
        "category": "Snacks"
    },
    "Soap": {
        "allowed_units": ["piece", "packet"],
        "category": "Personal Care"
    }
}

BASE_UNIT_CONVERSIONS = {
    "kg": ("kg", 1.0),
    "g": ("kg", 0.001),
    "litre": ("litre", 1.0),
    "ml": ("litre", 0.001),
    "piece": ("piece", 1.0),
    "packet": ("packet", 1.0),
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


def convert_to_base_unit(quantity, unit):
    """
    Convert quantity + unit into canonical base quantity and base unit
    (e.g., 500 g -> (0.5, 'kg'), 250 ml -> (0.25, 'litre')).
    """

    norm_unit = normalize_unit(unit)
    if quantity is None or norm_unit is None:
        return None, norm_unit

    qty = float(quantity)
    base_unit, factor = BASE_UNIT_CONVERSIONS.get(norm_unit, (norm_unit, 1.0))
    return round(qty * factor, 6), base_unit


def get_product_category(product_name):
    """
    Return the product category from PRODUCT_BUSINESS_RULES, or 'General'.
    """

    canonical = get_canonical_product_name(product_name)
    if canonical is None:
        return "General"

    return PRODUCT_BUSINESS_RULES[canonical].get("category", "General")


def register_product_rule(product_name, allowed_units, category="General"):
    """
    Register a product, its allowed units, and category into PRODUCT_BUSINESS_RULES.
    Returns (canonical_product_name, added_bool).
    """

    if not isinstance(product_name, str):
        return None, False

    cleaned_name = " ".join(product_name.split())
    if not cleaned_name:
        return None, False

    normalized_units = []
    for unit in allowed_units or []:
        norm = normalize_unit(unit)
        if norm and norm not in normalized_units:
            normalized_units.append(norm)

    if not normalized_units:
        return None, False

    existing = get_canonical_product_name(cleaned_name)
    if existing is not None:
        return existing, False

    cleaned_category = " ".join(str(category or "General").split()) or "General"
    PRODUCT_BUSINESS_RULES[cleaned_name] = {
        "allowed_units": normalized_units,
        "category": cleaned_category,
    }
    return cleaned_name, True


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
