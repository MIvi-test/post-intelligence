"""Synthetic one-pass office closure scenario for the local simulation lab."""

from backend.simulation.analytical import analyze
from backend.simulation.runner import run
from demo.simulation_lab import _snapshot


def compare_closure(payload):
    """Compare a chosen closure against the same fixed annual office snapshot."""
    office = payload.get("office")
    # Shares are scenario assumptions; the remainder is lost or deferred.
    routes = {
        "A": {"B": 0.5, "C": 0.3, "D": 0.2},
        "B": {"A": 0.4, "C": 0.3, "D": 0.2},
        "C": {"A": 0.4, "B": 0.4, "D": 0.1},
        "D": {"A": 0.4, "B": 0.3, "C": 0.2},
    }
    if not isinstance(office, str) or office not in routes:
        raise ValueError("Выберите отделение A, B, C или D.")
    snapshot = _snapshot("demo-office-closure", "office-demand-synthetic/1", [])
    snapshot["units"].update({"visits": "visits", "open_time": "hour"})
    # Annual demand and opening hours; capacities are per operator per hour.
    snapshot["data"] = {"offices": {
        "A": {"visits": 25000, "open_hours": 2000, "operators": 2, "service_per_hour": 8},
        "B": {"visits": 20000, "open_hours": 2000, "operators": 2, "service_per_hour": 8},
        "C": {"visits": 15000, "open_hours": 2000, "operators": 2, "service_per_hour": 7},
        "D": {"visits": 10000, "open_hours": 2000, "operators": 1, "service_per_hour": 7},
    }}
    return run(snapshot, {"data": {"closures": {office: routes[office]}}}, analyze)
