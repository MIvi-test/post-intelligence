"""Energy anomaly reconciliation and dispatch of calendar work to the navigator."""

import json
from dataclasses import asdict, is_dataclass
from hashlib import sha256
from datetime import datetime, timezone
from itertools import permutations
from math import asin, cos, isfinite, radians, sin, sqrt
from uuid import uuid4

from backend.database import install_schema, write_transaction
from backend.simulation.navigation import MAX_JOBS, compare_routes


_SCHEMA = """
CREATE TABLE IF NOT EXISTS energy_incident (
    id TEXT PRIMARY KEY,
    office_id TEXT NOT NULL,
    signal_source TEXT NOT NULL,
    resource TEXT NOT NULL,
    asset_id TEXT,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    work_id TEXT UNIQUE REFERENCES operations_work(id),
    repair_hours DOUBLE PRECISION,
    loss_per_hour DOUBLE PRECISION,
    safety_priority BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS energy_incident_scope
ON energy_incident(office_id, resource, signal_source, period_start);
CREATE TABLE IF NOT EXISTS energy_incident_observation (
    incident_id TEXT NOT NULL REFERENCES energy_incident(id),
    evidence_key TEXT NOT NULL,
    data JSONB NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (incident_id, evidence_key)
);
"""
_WHERE = """
SELECT i.*, w.status AS work_status, w.planned_at, w.planned_day, w.due_at
FROM energy_incident AS i LEFT JOIN operations_work AS w ON w.id = i.work_id
"""
_DISPATCHABLE = frozenset(("planned", "assigned", "accepted"))


def _number(value, label, minimum, maximum):
    if type(value) not in (int, float) or not minimum <= value <= maximum or not isfinite(value):
        raise ValueError(f"{label}: допустимое значение от {minimum} до {maximum}.")
    return value


def _distance(start, end):
    lat_a, lon_a = map(radians, start)
    lat_b, lon_b = map(radians, end)
    arc = sin((lat_b - lat_a) / 2) ** 2 + cos(lat_a) * cos(lat_b) * sin((lon_b - lon_a) / 2) ** 2
    return 2 * 6371 * asin(sqrt(min(1, arc))) * 1.5


class IncidentService:
    def __init__(self, app):
        self.app = app
        self.db = app.operations.db
        install_schema(self.db, _SCHEMA)

    def _get(self, incident_id):
        row = self.db.execute(_WHERE + " WHERE i.id = %s", (incident_id,)).fetchone()
        if row is None:
            raise LookupError("Инцидент не найден.")
        return row

    def _card(self, row):
        checks = self.db.execute(
            """SELECT data, recorded_at FROM energy_incident_observation
               WHERE incident_id = %s ORDER BY recorded_at DESC, evidence_key""", (row["id"],),
        ).fetchall()
        return {**row, "observations": checks, "dispatchable": row["work_status"] in _DISPATCHABLE}

    def list(self, query):
        start_offices = self.app.operations_offices()["offices"]
        office_ids = [office["id"] for office in start_offices]
        office_id = query.get("office_id", [""])[0]
        if office_id:
            self.app._work_office(office_id)
            office_ids = [office_id]
        rows = self.db.execute(
            _WHERE + " WHERE i.office_id = ANY(%s) ORDER BY i.created_at DESC, i.id", (office_ids,),
        )
        return {"incidents": [self._card(row) for row in rows.fetchall()], "offices": start_offices}

    def open_counts(self, office_ids):
        rows = self.db.execute(
            """SELECT i.office_id, count(*) AS total
               FROM energy_incident AS i LEFT JOIN operations_work AS w ON w.id = i.work_id
               WHERE i.office_id = ANY(%s) AND (w.status IS NULL OR w.status NOT IN ('verified', 'cancelled'))
               GROUP BY i.office_id""", (office_ids,),
        )
        return {row["office_id"]: row["total"] for row in rows}

    def register(self, payload):
        office = self.app._work_office(payload["office_id"], writing=True, action="operations.create")
        token = payload.get("import_token")
        if token:
            saved = self.app.saved_import(token)
            if saved["office_id"] != office["id"]:
                raise ValueError("Импорт относится к другому отделению.")
            report = saved["report"]
        elif payload.get("source_mode") == "daily":
            report = self.app.daily_diagnosis(payload)
        else:
            report = self.app.demo({
                "mode": "hourly", "office_id": office["id"],
                "start": payload["start"], "end": payload["end"],
            })
        card = next((item for item in report["recommendations"]
                     if item["status"] == "potential" and item["id"] == payload.get("recommendation_id")), None)
        if card is None:
            raise ValueError("Сигнал не найден в выбранном отчёте.")
        return {"incident": self.record_recommendation(card, token=token)}

    def record_recommendation(self, card, *, token=None):
        office = self.app._work_office(card["office_id"], writing=True, action="operations.create")
        evidence = card["evidence"][0]
        if is_dataclass(evidence):
            evidence = asdict(evidence)
        start = str(card["period"]["start"])
        end = str(card["period"]["end_exclusive"])
        observation = {
            "id": card["id"], "dataset": evidence["dataset_id"], "model": evidence["model_version"],
            "start": start, "end": end, "unit": card["unit"],
            "import_token": token, "hypothesis": card["hypothesis"], "checks": card["action"]["checks"],
            "quantity": card["observation"]["quantity"], "baseline": card["observation"]["baseline"],
            "excess": card["observation"]["excess"], "residual_cost_rub": card["observation"]["residual_cost_rub"],
        }
        evidence_data = json.dumps(observation, ensure_ascii=False, sort_keys=True, default=str)
        evidence_key = sha256(evidence_data.encode("utf-8")).hexdigest()
        with write_transaction(self.db):
            existing = self.db.execute(
                _WHERE + """
                   WHERE i.office_id = %s AND i.resource = %s AND i.signal_source = %s
                     AND i.asset_id IS NOT DISTINCT FROM %s
                     AND (EXISTS (
                         SELECT 1 FROM energy_incident_observation WHERE incident_id = i.id AND evidence_key = %s
                     ) OR ((w.status IS NULL OR w.status NOT IN ('verified', 'cancelled'))
                           AND i.period_start < %s AND i.period_end > %s))
                   ORDER BY i.created_at, i.id LIMIT 1
                """, (office["id"], card["resource"], evidence["source"], card["asset_id"], evidence_key,
                      end, start),
            ).fetchone()
            if existing is None:
                incident_id = uuid4().hex
                self.db.execute(
                    """INSERT INTO energy_incident
                       (id, office_id, resource, signal_source, asset_id, period_start, period_end, title)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    (incident_id, office["id"], card["resource"], evidence["source"], card["asset_id"],
                     start, end, "Расход выше расчётной базы"),
                )
            else:
                incident_id = existing["id"]
                self.db.execute(
                    """UPDATE energy_incident SET period_start = LEAST(period_start, %s),
                       period_end = GREATEST(period_end, %s) WHERE id = %s""",
                    (start, end, incident_id),
                )
            self.db.execute(
                """INSERT INTO energy_incident_observation (incident_id, evidence_key, data)
                   VALUES (%s, %s, %s::jsonb) ON CONFLICT DO NOTHING""",
                (incident_id, evidence_key, evidence_data),
            )
        return self._card(self._get(incident_id))

    def create_work(self, payload):
        row = self._get(payload.get("id"))
        self.app._work_office(row["office_id"], writing=True, action="operations.create")
        repair = _number(payload.get("repair_hours"), "Длительность работ, ч", 0.1, 24)
        loss = _number(payload.get("loss_per_hour"), "Оценка потерь, ₽/ч", 0, 1_000_000)
        safety = payload.get("safety_priority", False)
        if type(safety) is not bool:
            raise ValueError("Укажите признак аварийного приоритета.")
        with write_transaction(self.db):
            row = self._get(row["id"])
            if row["work_id"] is None:
                evidence = self._card(row)["observations"][0]["data"]
                work = self.app.create_work({
                    "office_id": row["office_id"], "work_type": "diagnosis", "asset_id": row["asset_id"],
                    "title": f"Выездная диагностика · {row['title']}",
                    "description": f"Инцидент {row['id']}\n{evidence['hypothesis']}",
                    "planned_at": payload["planned_at"], "due_at": payload["due_at"],
                })["work"]
                self.db.execute(
                    """UPDATE energy_incident SET work_id = %s, repair_hours = %s,
                       loss_per_hour = %s, safety_priority = %s WHERE id = %s""",
                    (work["id"], repair, loss, safety, row["id"]),
                )
        return {"incident": self._card(self._get(row["id"]))}

    def compare_routes(self, payload):
        ids = payload.get("incident_ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_JOBS or any(
            not isinstance(incident_id, str) for incident_id in ids
        ) or len(set(ids)) != len(ids):
            raise ValueError(f"Выберите от 1 до {MAX_JOBS} разных инцидентов.")
        start = self.app._work_office(payload["start_office_id"])
        coords = {start["id"]: self._point(start)}
        now = datetime.now(timezone.utc)
        jobs = []
        for incident_id in ids:
            row = self._get(incident_id)
            office = self.app._work_office(row["office_id"])
            if office["status"] == "archived" or row["work_status"] not in _DISPATCHABLE:
                raise ValueError("В маршрут можно включать только доступные незавершённые выезды.")
            coords[office["id"]] = self._point(office)
            planned = (datetime.fromisoformat(row["planned_at"]) - now).total_seconds() / 3600
            due = (datetime.fromisoformat(row["due_at"]) - now).total_seconds() / 3600
            jobs.append({
                "id": row["work_id"], "node": office["id"], "label": f"{office['name']} · Диагностика",
                "repair_hours": row["repair_hours"], "loss_per_hour": row["loss_per_hour"],
                "safety_priority": row["safety_priority"], "service_from_hours": max(0, planned),
                "completion_deadline_hours": max(0, due),
            })
        legs = []
        for origin, destination in permutations(coords, 2):
            distance = _distance(coords[origin], coords[destination])
            legs.append({"from_node": origin, "to_node": destination,
                         "distance_km": distance, "hours": distance / 30 + 5 / 60})
        return compare_routes({
            "crew": {"id": "Демо-бригада", "start_node": start["id"], "skills": [], "shift_end_hours": 8},
            "jobs": jobs, "legs": legs, "travel_cost_per_km": 25,
            "source": {"id": "incident-register/1", "label": "Выезды из реестра инцидентов",
                       "plan_start": now.isoformat(), "notes": [
                           "Расстояния по координатам × 1,5. Скорость 30 км/ч, 5 минут на выезд, ставка 25 ₽/км.",
                           "Длительность и потери заданы диспетчером. Горизонт смены 8 ч, календарные сроки обязательны.",
                           "Сценарий для одной доступной демонстрационной бригады. План служит диспетчеру для сравнения.",
                       ]},
        })

    @staticmethod
    def _point(office):
        if office["lat"] is None or office["lon"] is None:
            raise ValueError(f"У отделения {office['id']} отсутствуют координаты.")
        return float(office["lat"]), float(office["lon"])
