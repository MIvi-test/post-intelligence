import json
import unittest
from unittest.mock import patch
from uuid import uuid4
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from backend.analytics.archive import DemoArchive
from backend.database import Database
from demo.energy_web import REQUEST_ACTOR, WebDemo
from demo.access import Actor
from demo.incidents import IncidentService
from demo.operations import WorkConflict


class IncidentTests(unittest.TestCase):
    def test_archive_list_respects_scope_and_reads_fixture_without_work_actions(self):
        path = Path(__file__).resolve().parents[2] / "dataset" / "pei-demo-2026q3-v1.zip"
        with DemoArchive(path) as archive:
            app = WebDemo.__new__(WebDemo)
            app.archive = archive
            class Registry:
                def list_offices(self, *, scope_id=None, scope_region=None, include_archived=False, limit, offset):
                    assert include_archived
                    rows = [{"id": "DEMO-OPS-0001", "name": "Один", "region_id": "R01"},
                            {"id": "DEMO-OPS-0002", "name": "Два", "region_id": "R02"}]
                    return [row for row in rows if (scope_id is None or row["id"] == scope_id)
                            and (scope_region is None or row["region_id"] == scope_region)][offset:offset + limit]
            app.registry = Registry()
            service = IncidentService.__new__(IncidentService)
            service.app = app
            token = REQUEST_ACTOR.set(Actor("employee", "employee", office_id="DEMO-OPS-0001"))
            try:
                result = service.archive_list()
                self.assertEqual(result["dataset_id"], "pei-demo-2026q3-v1")
                self.assertEqual({row["office_id"] for row in result["incidents"]}, {"DEMO-OPS-0001"})
                self.assertNotIn("dispatchable", result["incidents"][0])
                self.assertNotIn("work_id", result["incidents"][0])
                REQUEST_ACTOR.set(Actor("unknown", "unknown"))
                with self.assertRaises(PermissionError):
                    service.archive_list()
            finally:
                REQUEST_ACTOR.reset(token)

    def test_signal_deduplication_calendar_and_dispatch(self):
        path = Path(__file__).resolve().parents[2] / "dataset" / "pei-demo-2026q3-v1.zip"
        with DemoArchive(path) as archive:
            app = WebDemo(archive)
            try:
                service = IncidentService(app)
                office = "DEMO-OPS-0012"
                source = {"mode": "hourly", "office_id": office, "start": "2026-07-06", "end": "2026-07-23"}
                card = app.demo(source)["recommendations"][0]
                request = {**source, "recommendation_id": card["id"]}
                incident = service.register(request)["incident"]
                self.assertEqual(service.register(request)["incident"]["id"], incident["id"])
                stored, = service.list({"office_id": [office]})["incidents"]
                self.assertEqual(len(stored["observations"]), 1)
                now = datetime.now(ZoneInfo(app.registry.get(office)["timezone"]))
                payload = {"id": incident["id"], "repair_hours": 1, "loss_per_hour": 100,
                           "planned_at": now.replace(tzinfo=None).isoformat(timespec="minutes"),
                           "due_at": (now + timedelta(hours=4)).replace(tzinfo=None).isoformat(timespec="minutes")}
                created = service.create_work(payload)["incident"]
                self.assertEqual(service.create_work(payload)["incident"]["work_id"], created["work_id"])
                self.assertEqual(len(app.operations.list_work(office_id=office)), 1)
                crew_name = "crew-" + uuid4().hex
                crew = service.create_crew({"name": crew_name, "start_office_id": office, "scope_type": "region"})
                route_request = {"incident_ids": [incident["id"]], "start_office_id": office, "crew_id": crew["id"]}
                result = service.compare_routes(route_request)
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual(result["service_area"]["value"], app.registry.get(office)["region_id"])
                self.assertIn("unavailable", result["map"]["plans"]["shortest"])
                with self.assertRaisesRegex(ValueError, "Бригада"):
                    service.compare_routes({**route_request, "crew_id": "invalid"})
                foreign = {**service._get(incident["id"]), "office_id": "foreign"}
                original_office = app._work_office
                def foreign_office(office_id, **kwargs):
                    result = original_office(office, **kwargs)
                    return {**result, "id": "foreign", "region_id": "foreign"} if office_id == "foreign" else result
                with patch.object(service, "_get", return_value=foreign), patch.object(app, "_work_office", side_effect=foreign_office):
                    with self.assertRaisesRegex(ValueError, "вне территории"):
                        service.compare_routes(route_request)
                self.assertEqual(result["inputs"]["jobs"][0]["id"], created["work_id"])
                with patch.object(app, "_work_rights", return_value={"allowed_transitions": []}):
                    restricted = service.compare_routes(route_request)
                self.assertEqual(restricted["status"], "succeeded")
                self.assertNotIn("assignment_plan_id", restricted)
                self.assertIn("assignment_unavailable", restricted)
                stale = service.compare_routes(route_request)
                request = {"plan_id": result["assignment_plan_id"], "choice": "economic", "assignee": crew_name}
                original_office = app._work_office
                def moved_office(office_id, **kwargs):
                    return {**original_office(office_id, **kwargs), "region_id": "moved-region"}
                with patch.object(app, "_work_office", side_effect=moved_office):
                    with self.assertRaisesRegex(WorkConflict, "Территория"):
                        service.assign_route(request)
                assigned = service.assign_route(request)
                self.assertEqual(assigned["works"][0]["id"], created["work_id"])
                self.assertEqual(service.assign_route(request), assigned)
                self.assertEqual(app.operations.get_work(created["work_id"])["assignee"], crew_name)
                self.assertEqual(assigned["works"][0]["planned_day"], created["planned_day"])
                already_assigned = service.compare_routes(route_request)
                self.assertEqual(already_assigned["status"], "succeeded")
                self.assertNotIn("assignment_plan_id", already_assigned)
                self.assertIn("assignment_unavailable", already_assigned)
                with self.assertRaises(WorkConflict):
                    service.assign_route({**request, "assignee": "crew-2"})
                with self.assertRaises(WorkConflict):
                    service.assign_route({**request, "plan_id": stale["assignment_plan_id"]})
                app.operations.transition(created["work_id"], "cancelled", 2, "operations", note="Cancelled")
                with self.assertRaisesRegex(ValueError, "незавершённые"):
                    service.compare_routes(route_request)
            finally:
                app.close()

    def test_assignment_rolls_back_all_works_on_failure(self):
        database = Database().temporary()
        self.addCleanup(database.drop)
        path = Path(__file__).resolve().parents[2] / "dataset" / "pei-demo-2026q3-v1.zip"
        with DemoArchive(path) as archive:
            app = WebDemo(archive, database=database)
            try:
                office = "DEMO-OPS-0012"
                fields = {"office_id": office, "work_type": "repair", "title": "Проверка",
                          "planned_at": "2026-12-01T09:00:00+03:00", "due_at": "2026-12-01T12:00:00+03:00"}
                works = [app.operations.create_work(fields, "operator") for _ in range(2)]
                ids = [work["id"] for work in works]
                crew = app.incidents.create_crew({"name": "crew", "start_office_id": office, "scope_type": "region"})
                snapshot = {"crew": crew, "service_area": {"type": "region", "value": app.registry.get(office)["region_id"], "region_id": app.registry.get(office)["region_id"]}, "start_office_id": office, "versions": {work["id"]: {"version": 1, "office_id": office} for work in works},
                            "plans": {"shortest": ids, "economic": ids}}
                plan_id = uuid4().hex
                app.operations.db.execute(
                    "INSERT INTO navigation_assignment_plan (id,actor,created_at,snapshot) VALUES (%s,%s,now(),%s::jsonb)",
                    (plan_id, app._actor_name(), json.dumps(snapshot)),
                )
                original = app.operations.transition
                def fail_second(work_id, *args, **kwargs):
                    if work_id == ids[1]:
                        raise RuntimeError("simulated failure")
                    return original(work_id, *args, **kwargs)
                request = {"plan_id": plan_id, "choice": "shortest", "assignee": "crew"}
                with patch.object(app.operations, "transition", side_effect=fail_second):
                    with self.assertRaisesRegex(RuntimeError, "simulated failure"):
                        app.incidents.assign_route(request)
                self.assertEqual([app.operations.get_work(i)["status"] for i in ids], ["planned", "planned"])
                self.assertEqual(len(app.incidents.assign_route(request)["works"]), 2)
            finally:
                app.close()
