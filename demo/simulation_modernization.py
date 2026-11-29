"""Synthetic equipment replacement comparison for the local demo."""

from datetime import date

from backend.simulation.analytical import analyze
from backend.simulation.runner import run
from demo.simulation_lab import _snapshot


def compare_modernization(payload):
    """Compare one fixed asset with replacement during the frozen 2026 period."""
    day = payload.get("date", "2026-07-02")
    if not isinstance(day, str):
        raise ValueError("Укажите дату замены в 2026 году.")
    try:
        parsed = date.fromisoformat(day)
    except ValueError:
        raise ValueError("Укажите дату замены в формате ГГГГ-ММ-ДД.") from None
    if day != parsed.isoformat() or not date(2026, 1, 1) <= parsed < date(2027, 1, 1):
        raise ValueError("Дата замены должна находиться в 2026 году.")
    capex = payload.get("capex", 500000)
    if type(capex) not in (int, float) or not 0 <= capex <= 100_000_000:
        raise ValueError("Укажите стоимость замены от 0 до 100 000 000 ₽.")
    asset = {"id": "Вентиляция", "office_id": "DEMO-A", "age_years": 8,
             "beta": 2, "eta_years": 12, "life_years": 15}
    snapshot = _snapshot("demo-modernization", "modernization-synthetic/1", [asset])
    snapshot["units"]["asset_age"] = "year"
    replacement = {"id": asset["id"], "date": day, "capex": capex}
    return run(snapshot, {"data": {"replacements": [replacement]}}, analyze)
