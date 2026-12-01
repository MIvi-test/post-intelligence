"""Risk-unit mapping for archive-backed demo assets."""


def risk_unit_and_count(row):
    """Legacy rows represent one assembly; invalid new values remain unknown."""
    unit = row.get("risk_unit", "assembly")
    if unit == "assembly":
        return unit, 1
    if unit != "physical_unit":
        return unit, None
    try:
        raw = row.get("quantity")
        quantity = int(raw)
        if isinstance(raw, bool) or quantity < 1 or str(quantity) != str(raw).strip():
            return unit, None
        return unit, quantity
    except (TypeError, ValueError):
        return unit, None
