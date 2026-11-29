"""Adapt the synthetic Q3 archive's open crisis to navigator inputs."""

from datetime import datetime

from demo.workflow_bridge import archive_rows

ARCHIVE_OFFICES = frozenset(f"DEMO-OPS-{n:04d}" for n in (22, 23, 24))
_CREW = "R01/CREW1"
_START = datetime.fromisoformat("2026-09-30T09:00:00+00:00")


def _one(rows, description):
    if len(rows) != 1:
        raise ValueError(f"expected one {description}, found {len(rows)}")
    return rows[0]


def _time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def build_archive_case(archive):
    """Build a deterministic synthetic case; times are hours and costs are RUB."""
    crew_row = _one([r for r in archive_rows(archive, "crews") if r["id"] == _CREW], "crew R01/CREW1")
    availability = _one([r for r in archive_rows(archive, "crew_availability")
                         if r["crew_id"] == _CREW and r["availability"] == "on_call"
                         and _time(r["start"]) <= _START < _time(r["end"])], "crew availability window")
    incidents = [r for r in archive_rows(archive, "incidents")
                 if r["office_id"] in ARCHIVE_OFFICES and r["status"] == "open"]
    ids = {incident["id"] for incident in incidents}
    orders = [r for r in archive_rows(archive, "work_orders") if r["incident_id"] in ids]
    jobs = []
    for office in sorted(ARCHIVE_OFFICES):
        incident = _one([r for r in incidents if r["office_id"] == office], f"open incident for {office}")
        order = _one([r for r in orders if r["incident_id"] == incident["id"]
                      and r["office_id"] == office and r["status"] == "unassigned"],
                     f"unassigned work order for {incident['id']}")
        if order["type"] != "onsite_diagnostics":
            raise ValueError(f"unsupported work type for {order['id']}: {order['type']}")
        opened = _time(incident["opened_at"])
        if opened > _START:
            raise ValueError(f"incident {incident['id']} opens after plan start")
        due = _time(order["due_at"])
        jobs.append({"id": incident["id"], "node": office,
                     "label": f"Выездная диагностика · {office}",
                     "repair_hours": 1.0, "loss_per_hour": float(incident["estimated_loss_rate_rub_hour"]),
                     "required_skill": "electrical", "available": True,
                     "completion_deadline_hours": (due - _START).total_seconds() / 3600})

    nodes = ARCHIVE_OFFICES | {_CREW}
    selected = [r for r in archive_rows(archive, "travel_matrix")
                if r["from_id"] in nodes and r["to_id"] in nodes and r["from_id"] != r["to_id"]]
    legs = []
    for origin in sorted(nodes):
        for destination in sorted(nodes - {origin}):
            row = _one([r for r in selected if r["from_id"] == origin and r["to_id"] == destination],
                       f"travel matrix leg {origin} -> {destination}")
            legs.append({"from_node": origin, "to_node": destination,
                         "hours": float(row["minutes"]) / 60, "distance_km": float(row["distance_km"])})
    return {
        "crew": {"id": _CREW, "start_node": _CREW, "skills": crew_row["skills"].split("|"),
                 "shift_end_hours": (_time(availability["end"]) - _START).total_seconds() / 3600},
        "jobs": jobs, "legs": legs, "travel_cost_per_km": 25.0,
        "source": {"id": archive.manifest["dataset_id"], "label": "Синтетический архив PEI, кризис 0022–0024",
                   "plan_start": "2026-09-30T09:00:00Z", "notes": [
                       "Источники в демо-архиве: инциденты, заявки, бригады, дежурства и направленная матрица поездок.",
                       "Архивная матрица использует сферическое расстояние с коэффициентом 1,5, скорость 30 км/ч и 5 минут на выезд.",
                       "В модели бригада доступна непрерывно до конца архивного окна дежурства. ОПС доступны для выезда.",
                       "Выездная диагностика занимает 1 час, требует электрика и условно завершает восстановление.",
                       "Архивный срок заявки считается обязательным сроком завершения. Стоимость поездки принята равной 25 ₽/км.",
                       "Аварийный приоритет по требованиям безопасности в этом наборе не задан.",
                   ]},
    }
