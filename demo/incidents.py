"""Energy anomaly reconciliation and dispatch of calendar work to the navigator."""

import json
from dataclasses import asdict, is_dataclass
from hashlib import sha256
from datetime import datetime, timedelta, timezone
from itertools import permutations
from math import asin, cos, isfinite, radians, sin, sqrt
from uuid import uuid4

from psycopg.errors import UniqueViolation

from backend.database import install_schema, write_transaction
from backend.simulation.navigation import MAX_JOBS, compare_routes
from demo.operations import WorkConflict
from demo.road_routing import RoadRoutingInputError, RoadRoutingUnavailable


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
CREATE TABLE IF NOT EXISTS navigation_crew (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    start_office_id TEXT NOT NULL,
    scope_type TEXT NOT NULL,
    scope_value TEXT NOT NULL,
    region_id TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS navigation_crew_name ON navigation_crew (lower(name));
CREATE TABLE IF NOT EXISTS navigation_assignment_plan (
    id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    snapshot JSONB NOT NULL,
    assignment JSONB
);
CREATE TABLE IF NOT EXISTS energy_incident_observation (
    incident_id TEXT NOT NULL REFERENCES energy_incident(id),
    evidence_key TEXT NOT NULL,
    data JSONB NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (incident_id, evidence_key)
);
"""
_WHERE = """
SELECT i.*, w.status AS work_status, w.planned_at, w.planned_day, w.due_at, w.assignee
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

    def archive_list(self):
        from demo.workflow_bridge import archive_rows

        scope = self.app._scope_filters("operations.read")
        offices = []
        while True:
            page = self.app.registry.list_offices(limit=500, offset=len(offices), include_archived=True, **scope)
            offices.extend(page)
            if len(page) < 500:
                break
        office_ids = {row["id"] for row in offices}
        fields = ("id", "office_id", "type", "opened_at", "detected_at", "status", "severity",
                  "restored_at", "impact", "estimated_loss_rate_rub_hour", "response_minutes", "restoration_minutes")
        rows = archive_rows(self.app.archive, "incidents", filters={"office_id": office_ids}) if (
            office_ids and self.app.archive.has_table("incidents")
        ) else ()
        return {"dataset_id": self.app.archive.manifest["dataset_id"],
                "incidents": [{key: row.get(key) for key in fields} for row in rows if row.get("office_id") in office_ids],
                "offices": [{key: row.get(key) for key in ("id", "name", "region_id")} for row in offices]}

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

    def list_crews(self, visible_office_ids):
        rows = self.db.execute("SELECT id, name, start_office_id, scope_type, scope_value, region_id FROM navigation_crew ORDER BY name, id").fetchall()
        return [row for row in rows if row["start_office_id"] in visible_office_ids]

    def create_crew(self, payload):
        name = payload.get("name")
        if (not isinstance(name, str) or not name.strip() or len(name.strip()) > 120
                or any(ord(c) < 32 or ord(c) == 127 for c in name)):
            raise ValueError("Укажите название бригады длиной до 120 символов.")
        base = self.app._work_office(payload.get("start_office_id"), writing=True, action="operations.assign")
        scope_type = payload.get("scope_type")
        if scope_type not in ("group", "region"):
            raise ValueError("Выберите группу или область обслуживания.")
        value = base.get("group_id" if scope_type == "group" else "region_id")
        if not value:
            raise ValueError("У базы не указана выбранная территория в реестре.")
        crew_id = uuid4().hex
        try:
            with write_transaction(self.db):
                self.db.execute("INSERT INTO navigation_crew (id,name,start_office_id,scope_type,scope_value,region_id,created_by) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                                (crew_id, name.strip(), base["id"], scope_type, value, base["region_id"], self.app._actor_name()))
        except UniqueViolation:
            raise ValueError("Бригада с таким названием уже существует.") from None
        return {"id": crew_id, "name": name.strip(), "start_office_id": base["id"], "scope_type": scope_type, "scope_value": value, "region_id": base["region_id"]}

    def _crew(self, crew_id):
        if not isinstance(crew_id, str):
            raise ValueError("Выберите бригаду из справочника.")
        crew = self.db.execute("SELECT id, name, start_office_id, scope_type, scope_value, region_id FROM navigation_crew WHERE id=%s", (crew_id,)).fetchone()
        if crew is None:
            raise ValueError("Бригада не найдена. Выберите бригаду из справочника.")
        self.app._work_office(crew["start_office_id"])
        return crew

    def compare_routes(self, payload):
        # Lock the calculation and its work versions into one consistent snapshot.
        with write_transaction(self.db):
            return self._compare_routes(payload)

    def _compare_routes(self, payload):
        ids = payload.get("incident_ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_JOBS or any(
            not isinstance(incident_id, str) for incident_id in ids
        ) or len(set(ids)) != len(ids):
            raise ValueError(f"Выберите от 1 до {MAX_JOBS} разных инцидентов.")
        crew = self._crew(payload.get("crew_id"))
        start = self.app._work_office(crew["start_office_id"])
        if payload.get("start_office_id") != start["id"]:
            raise ValueError("База бригады не совпадает с выбранным стартовым отделением.")
        scope_type = crew["scope_type"]
        if scope_type not in ("group", "region"):
            raise ValueError("Выберите территорию обслуживания бригады.")
        scope_field = "group_id" if scope_type == "group" else "region_id"
        scope_value = crew["scope_value"]
        if not scope_value or start.get(scope_field) != scope_value or start.get("region_id") != crew["region_id"]:
            raise ValueError("Территория базы бригады изменилась в реестре.")
        def check_scope(office):
            # Group identifiers are only meaningful within a region.
            if office.get("region_id") != start.get("region_id") or office.get(scope_field) != scope_value:
                raise ValueError("Выезд находится вне территории обслуживания бригады.")
        coords = {start["id"]: self._point(start)}
        now = datetime.now(timezone.utc)
        jobs = []
        for incident_id in ids:
            row = self._get(incident_id)
            office = self.app._work_office(row["office_id"])
            check_scope(office)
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
        result = compare_routes({
            "crew": {"id": crew["name"], "start_node": start["id"], "skills": [], "shift_end_hours": 8},
            "jobs": jobs, "legs": legs, "travel_cost_per_km": 25,
            "source": {"id": "incident-register/1", "label": "Выезды из реестра инцидентов",
                       "plan_start": now.isoformat(), "notes": [
                           "Расстояния по координатам × 1,5. Скорость 30 км/ч, 5 минут на выезд, ставка 25 ₽/км.",
                           "Длительность и потери заданы диспетчером. Горизонт смены 8 ч, календарные сроки обязательны.",
                           "Доступность бригады и график следует проверить диспетчеру; GPS не подключён.",
                       ]},
        })
        result["crew"] = crew
        result["service_area"] = {"type": scope_type, "value": scope_value, "region_id": start["region_id"]}
        result["map"] = {"points": [{"id": key, "lat": value[0], "lon": value[1]} for key, value in coords.items()],
                         "plans": {}, "tile_url": self.app.road_routing.tile_url}
        if result["status"] == "succeeded":
            for choice in ("shortest", "economic"):
                ordered = [start["id"]] + [step["node"] for step in result["plans"][choice]["steps"]]
                # Repeated visits at one office do not require a separate road segment.
                ordered = [node for index, node in enumerate(ordered) if index == 0 or node != ordered[index - 1]]
                try:
                    if len(ordered) < 2:
                        raise RoadRoutingInputError("Все работы находятся в точке базы.")
                    points = [{"id": node, "lat": coords[node][0], "lon": coords[node][1]} for node in ordered]
                    result["map"]["plans"][choice] = self.app.road_routing.route(points, preserve_order=True)
                except (RoadRoutingInputError, RoadRoutingUnavailable) as exc:
                    result["map"]["plans"][choice] = {"unavailable": str(exc)}
            versions = {}
            assignable = True
            for job in jobs:
                work = self.app.operations.get_work(job["id"])
                office = self.app._work_office(work["office_id"])
                if "assigned" not in self.app._work_rights(work, office)["allowed_transitions"]:
                    assignable = False
                versions[job["id"]] = {"version": work["version"], "office_id": work["office_id"]}
            if not assignable:
                result["assignment_unavailable"] = "Назначение недоступно: проверьте статус работ и право назначения во всех отделениях."
                return result
            snapshot = {"crew": crew, "service_area": result["service_area"], "start_office_id": start["id"], "versions": versions, "plans": {
                choice: [step["id"] for step in result["plans"][choice]["steps"]]
                for choice in ("shortest", "economic")
            }}
            plan_id = uuid4().hex
            self.db.execute(
                "INSERT INTO navigation_assignment_plan (id, actor, created_at, snapshot) VALUES (%s,%s,%s,%s::jsonb)",
                (plan_id, self.app._actor_name(), now, json.dumps(snapshot)),
            )
            result["assignment_plan_id"] = plan_id
        return result

    def assign_route(self, payload):
        """Confirm one saved plan atomically; identical retries return its assignment."""
        if not isinstance(payload, dict):
            raise ValueError("Укажите параметры назначения.")
        plan_id, choice, assignee = (payload.get(key) for key in ("plan_id", "choice", "assignee"))
        if not isinstance(plan_id, str) or len(plan_id) != 32 or choice not in ("shortest", "economic"):
            raise ValueError("Выберите рассчитанный план.")
        if (not isinstance(assignee, str) or not assignee.strip() or len(assignee.strip()) > 120
                or any(ord(c) < 32 or ord(c) == 127 for c in assignee)):
            raise ValueError("Укажите исполнителя длиной до 120 символов.")
        assignee = assignee.strip()
        actor = self.app._actor_name()
        with write_transaction(self.db):
            plan = self.db.execute("SELECT * FROM navigation_assignment_plan WHERE id=%s", (plan_id,)).fetchone()
            if plan is None or plan["actor"] != actor:
                raise LookupError("Расчёт не найден. Выполните расчёт заново.")
            snapshot = plan["snapshot"]
            # Recheck authority even on a retry, including archived-office checks.
            for entry in snapshot["versions"].values():
                self.app._work_office(entry["office_id"], writing=True, action="operations.assign")
            saved_crew = snapshot.get("crew")
            if not saved_crew or self._crew(saved_crew["id"]) != saved_crew:
                raise WorkConflict("Данные бригады изменились. Выполните расчёт заново.")
            if assignee != saved_crew["name"]:
                raise WorkConflict("Исполнитель не совпадает с выбранной бригадой.")
            area = snapshot.get("service_area")
            if not area:
                raise WorkConflict("Расчёт не содержит территории обслуживания. Выполните расчёт заново.")
            if area:
                base = self.app._work_office(snapshot["start_office_id"])
                field = "group_id" if area["type"] == "group" else "region_id"
                for office_id in [base["id"], *(entry["office_id"] for entry in snapshot["versions"].values())]:
                    office = self.app._work_office(office_id)
                    if office.get("region_id") != area["region_id"] or office.get(field) != area["value"]:
                        raise WorkConflict("Территория обслуживания изменилась. Выполните расчёт заново.")
            previous = plan["assignment"]
            if previous is not None:
                if previous["choice"] != choice or previous["assignee"] != assignee:
                    raise WorkConflict("Этот расчёт уже подтверждён с другими параметрами.")
                return previous
            if datetime.now(timezone.utc) - plan["created_at"] > timedelta(minutes=15):
                raise WorkConflict("Расчёт устарел. Выполните его заново.")
            works = []
            for work_id in snapshot["plans"][choice]:
                work = self.app.operations.get_work(work_id)
                saved = snapshot["versions"][work_id]
                if (work["version"] != saved["version"] or work["office_id"] != saved["office_id"]
                        or work["status"] not in ("planned", "rejected")):
                    raise WorkConflict("Работа изменилась или уже назначена. Выполните расчёт заново.")
                works.append(work)
            assigned = []
            for index, work in enumerate(works, 1):
                updated = self.app.operations.transition(
                    work["id"], "assigned", work["version"], actor, assignee=assignee,
                    note=f"Маршрут {plan_id}, {choice}, остановка {index} из {len(works)}",
                )
                assigned.append({"id": updated["id"], "office_id": updated["office_id"],
                                 "title": updated["title"], "planned_day": updated["planned_day"],
                                 "version": updated["version"]})
            assignment = {"plan_id": plan_id, "choice": choice, "assignee": assignee, "works": assigned}
            self.db.execute("UPDATE navigation_assignment_plan SET assignment=%s::jsonb WHERE id=%s",
                            (json.dumps(assignment, ensure_ascii=False), plan_id))
            return assignment

    @staticmethod
    def _point(office):
        if office["lat"] is None or office["lon"] is None:
            raise ValueError(f"У отделения {office['id']} отсутствуют координаты.")
        return float(office["lat"]), float(office["lon"])
