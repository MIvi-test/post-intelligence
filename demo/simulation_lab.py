"""Synthetic staffing and reliability comparisons for the local browser demo."""

import math
import hashlib
import json
from datetime import date, timedelta

from backend.simulation.analytical import analyze
from backend.simulation.runner import run


def scope_snapshot_id(dataset, mode, scope, inputs):
    """Identify the materialized inputs and actual authorized selection deterministically."""
    encoded = json.dumps({"scope": scope, "inputs": inputs}, sort_keys=True,
                         ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"{dataset}:{mode}:{hashlib.sha256(encoded).hexdigest()}"


def _snapshot(snapshot_id, source_id, assets):
    return {
        "id": snapshot_id,
        "version": "1",
        "period": {"start": "2026-01-01", "end": "2027-01-01", "timezone": "Europe/Moscow"},
        "calendar": {"working_days": 250, "hours_per_workday": 8},
        "units": {"time": "workday", "currency": "RUB"},
        "sources": [{"id": source_id, "origin": "synthetic"}],
        "inputs": {
            "planned": 10,
            "other": 0,
            "assets": assets,
            "horizon_years": 1,
            "working_days": 250,
            "mu": 4,
            "crews": 4,
            "candidates": list(range(3, 12)),
            "crew_cost": 8000,
            "waiting_loss": 15000,
            "wait_limit_days": 1,
            "quantile": 0.95,
            "budget": None,
            "max_wait_breach": None,
        },
    }


def compare_crews(payload, *, scoped=None):
    crews = payload.get("crews")
    if type(crews) is not int or not 1 <= crews <= 11:
        raise ValueError("Введите целое число бригад от 1 до 11.")

    limits = {}
    for field, upper, message in (
        ("budget", None, "Бюджет должен быть неотрицательным конечным числом."),
        ("max_wait_breach", 1, "Вероятность нарушения SLA должна быть от 0 до 1."),
    ):
        value = payload.get(field)
        if value is not None:
            if (type(value) not in (int, float) or (type(value) is float and not math.isfinite(value))
                    or value < 0 or (upper is not None and value > upper)):
                raise ValueError(message)
            limits[field] = value

    arrival_rate = payload.get("arrival_rate")
    if arrival_rate is not None:
        if (type(arrival_rate) not in (int, float) or not math.isfinite(arrival_rate)
                or not 0 < arrival_rate <= 1000):
            raise ValueError("Поток должен быть больше нуля и не выше 1000 заявок за рабочий день.")
        limits["planned"] = arrival_rate

    snapshot = _snapshot("demo-staffing", "staffing-acceptance/1", [])
    if scoped is not None:
        if not scoped["assets"]:
            raise ValueError("В выбранной области нет активных архивных позиций оборудования на дату среза.")
        snapshot["inputs"]["assets"] = scoped["assets"]
        if "planned" in limits:
            snapshot["inputs"]["planned"] = limits.pop("planned")
        snapshot["id"] = scope_snapshot_id(scoped["dataset_id"], "staffing", scoped["scope"], snapshot["inputs"])
        snapshot["sources"] = [scoped["source"]]
        start = date.fromisoformat(scoped["as_of"])
        snapshot["period"].update(start=start.isoformat(), end=(start + timedelta(days=365)).isoformat())
    result = run(snapshot, {"inputs": {"crews": crews, **limits}}, analyze)
    if scoped is not None:
        result["scope"] = scoped["scope"]
        result["assumptions"].append("Возраст и срок службы из архива; beta=2, eta=срок службы. Прогнозные первые отказы добавляются к заданному потоку заявок; 250 рабочих дней и параметры бригад условные.")
    return result


def compare_aging(payload, *, scoped=None):
    extra_years = payload.get("extra_years")
    if type(extra_years) is not int or not 0 <= extra_years <= 20:
        raise ValueError("Введите целое число дополнительных лет от 0 до 20.")

    assets = [
        {"id": "ИБП", "office_id": "DEMO-A", "age_years": 4, "beta": 1, "eta_years": 10},
        {"id": "Вентиляция", "office_id": "DEMO-A", "age_years": 6, "beta": 2, "eta_years": 12},
        {"id": "Насос", "office_id": "DEMO-B", "age_years": 8, "beta": 3, "eta_years": 15},
    ]
    if scoped is not None:
        assets = scoped["assets"]
        if not assets:
            raise ValueError("В выбранной области нет активных архивных позиций оборудования на дату среза.")
    snapshot = _snapshot("demo-aging", "asset-reliability/1", assets)
    if scoped is not None:
        snapshot["id"] = scope_snapshot_id(scoped["dataset_id"], "aging", scoped["scope"], assets)
        snapshot["sources"] = [scoped["source"]]
        start = date.fromisoformat(scoped["as_of"])
        snapshot["period"].update(start=start.isoformat(), end=(start + timedelta(days=365)).isoformat())
    snapshot["units"]["asset_age"] = "year"
    older_assets = [dict(asset, age_years=asset["age_years"] + extra_years) for asset in assets]
    result = run(snapshot, {"inputs": {"assets": older_assets}}, analyze)
    if scoped is not None:
        result["scope"] = scoped["scope"]
        result["assumptions"].append("Возраст и срок службы из архива; beta=2, eta=срок службы. Одна строка — одна логическая позиция независимо от количества. Остальные параметры очереди условные.")
    return result
