"""Synthetic finite-horizon crisis comparison for the local demo.

Hours are elapsed from the beginning of the scenario; both alternatives use the
same backlog, fixed travel times, shifts, stock and loss rates. Only the time
of the spare-parts delivery changes. No live operational data is modified.
"""

import math
from copy import deepcopy

from backend.simulation.analytical import analyze
from backend.simulation.runner import run
from demo.simulation_lab import _snapshot


def compare_crisis(payload):
    """Compare delivery at hour 24 with a user-selected hour from 0 to 48."""
    delivery = payload.get("delivery_hour", 4)
    if (type(delivery) not in (int, float) or not math.isfinite(delivery)
            or not 0 <= delivery <= 48):
        raise ValueError("Укажите время поставки от 0 до 48 часов.")
    events = {
        "mode": "crisis", "horizon_hours": 48, "sla_hours": 24,
        "crews": [
            {"id": "Бригада 1", "office_id": "DEMO-A", "skills": ["электрика", "механика"],
             "shifts": [[0, 8], [24, 32]]},
            {"id": "Бригада 2", "office_id": "DEMO-B", "skills": ["механика"],
             "shifts": [[0, 8], [24, 32]]},
        ],
        "parts": {"модуль": 1},
        "deliveries": [{"at": 24, "parts": {"модуль": 2}}],
        "backlog": [
            {"id": "Авария A", "office_id": "DEMO-A", "arrival": 0, "priority": 3,
             "skill": "электрика", "repair_hours": 2, "travel_hours": 1,
             "parts": {"модуль": 1}, "loss_per_hour": 2000},
            {"id": "Авария B", "office_id": "DEMO-B", "arrival": 0, "priority": 2,
             "skill": "электрика", "repair_hours": 3, "travel_hours": 1,
             "parts": {"модуль": 1}, "loss_per_hour": 1500},
            {"id": "Авария C", "office_id": "DEMO-C", "arrival": 0, "priority": 1,
             "skill": "механика", "repair_hours": 3, "travel_hours": 1,
             "loss_per_hour": 1000},
        ],
        "arrivals": [
            {"id": "Авария D", "office_id": "DEMO-D", "arrival": 6, "priority": 2,
             "skill": "механика", "repair_hours": 3, "travel_hours": 1,
             "parts": {"модуль": 1}, "loss_per_hour": 1200},
        ],
    }
    snapshot = _snapshot("demo-crisis", "crisis-synthetic/1", [])
    snapshot["period"]["end"] = "2026-01-03"
    snapshot["calendar"]["working_days"] = 2
    snapshot["inputs"].update(horizon_years=2 / 365, working_days=2)
    snapshot["units"]["events_time"] = "hour"
    snapshot["data"] = {"events": events}
    variant = deepcopy(events)
    variant["deliveries"][0]["at"] = delivery
    return run(snapshot, {"data": {"events": variant}}, analyze,
               max_nodes=20, max_events=100)
