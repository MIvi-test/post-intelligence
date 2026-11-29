"""Synthetic staffing comparison for the local browser demo."""

from backend.simulation.analytical import analyze
from backend.simulation.runner import run


def compare_crews(payload):
    crews = payload.get("crews")
    if type(crews) is not int or not 1 <= crews <= 11:
        raise ValueError("Введите целое число бригад от 1 до 11.")

    snapshot = {
        "id": "demo-staffing",
        "version": "1",
        "period": {"start": "2026-01-01", "end": "2027-01-01", "timezone": "Europe/Moscow"},
        "calendar": {"working_days": 250, "hours_per_workday": 8},
        "units": {"time": "workday", "currency": "RUB"},
        "sources": [{"id": "staffing-acceptance/1", "origin": "synthetic"}],
        "inputs": {
            "planned": 10,
            "other": 0,
            "assets": [],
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
    return run(snapshot, {"inputs": {"crews": crews}}, analyze)
