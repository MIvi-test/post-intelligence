"""Synthetic finite-horizon crisis comparison for the local demo.

Hours are elapsed from the beginning of the scenario; both alternatives use the
same backlog, fixed travel times, shifts, stock and loss rates. Only the time
of the spare-parts delivery changes. No live operational data is modified.
"""

from copy import deepcopy

from backend.simulation.analytical import analyze
from backend.simulation.runner import run
from demo.simulation_lab import _snapshot, scope_snapshot_id


def compare_crisis(payload, *, scoped=None):
    """Compare delivery at hour 24 with a user-selected hour from 0 to 48."""
    delivery = payload.get("delivery_hour", 4)
    if type(delivery) not in (int, float) or not 0 <= delivery <= 48:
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
    if scoped is not None:
        incidents = scoped["incidents"]
        events = {"mode": "crisis", "horizon_hours": 48, "sla_hours": 24,
                  "crews": [{"id": f"Модельная бригада {i}", "office_id": incidents[0]["office_id"],
                              "skills": ["ремонт"], "shifts": [[0, 8], [24, 32]]} for i in (1, 2)],
                  "parts": {"модуль": 1}, "deliveries": [{"at": 24, "parts": {"модуль": len(incidents)}}],
                  "backlog": [{"id": row["id"], "office_id": row["office_id"], "arrival": 0,
                               "priority": int(row["severity"]), "skill": "ремонт",
                               "repair_hours": float(row["restoration_minutes"]) / 60, "travel_hours": 0,
                               "parts": {"модуль": 1}, "loss_per_hour": float(row["estimated_loss_rate_rub_hour"])}
                              for row in incidents], "arrivals": []}
    snapshot = _snapshot("demo-crisis", "crisis-synthetic/1", [])
    if scoped is not None:
        snapshot["id"] = scope_snapshot_id(scoped["source"]["id"], "crisis", scoped["scope"], events)
        snapshot["sources"] = [scoped["source"]]
        snapshot["period"]["start"] = "2026-01-20"
    snapshot["period"]["end"] = "2026-01-22" if scoped is not None else "2026-01-03"
    snapshot["calendar"]["working_days"] = 2
    snapshot["inputs"].update(horizon_years=2 / 365, working_days=2)
    snapshot["units"]["events_time"] = "hour"
    snapshot["data"] = {"events": events}
    variant = deepcopy(events)
    variant["deliveries"][0]["at"] = delivery
    result = run(snapshot, {"data": {"events": variant}}, analyze,
                 max_nodes=1000 if scoped is not None else 20, max_events=10000 if scoped is not None else 100)
    if scoped is not None:
        result["scope"] = {**scoped["scope"], "incident_count": len(scoped["incidents"])}
        result["assumptions"].append("Архивные аварии 20 января считаются одновременно поступившими; историческое время восстановления используется как длительность ремонта, потери — архивная оценка. Две условные бригады, смены, запас и доставка модельные; время пути равно нулю.")
    return result
