"""Synthetic equipment replacement comparison for the local demo."""

from datetime import date

from backend.simulation.analytical import analyze
from backend.simulation.runner import run
from demo.simulation_lab import _snapshot, scope_snapshot_id


def compare_modernization(payload, *, scoped=None):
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
    assets = [asset]
    if scoped is not None:
        assets = scoped["assets"]
        if not assets:
            raise ValueError("В выбранной области нет активных архивных позиций на начало 2026 года.")
        asset = sorted(assets, key=lambda row: (-row["age_years"], row["id"]))[0]
    snapshot = _snapshot("demo-modernization", "modernization-synthetic/1", assets)
    if scoped is not None:
        snapshot["id"] = scope_snapshot_id(scoped["dataset_id"], "modernization", scoped["scope"], assets)
        snapshot["sources"] = [scoped["source"]]
    snapshot["units"]["asset_age"] = "year"
    replacement = {"id": asset["id"], "date": day, "capex": capex}
    result = run(snapshot, {"data": {"replacements": [replacement]}}, analyze)
    if scoped is not None:
        result["scope"] = scoped["scope"]
        result["selected_asset"] = asset
        result["assumptions"].append("Заменяется самая старая активная архивная позиция выбранных ОПС; при равном возрасте используется меньший id. Стоимость задаётся пользователем. beta=2, eta=архивный срок службы; одна строка — одна позиция.")
    return result
