import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from backend.analytics.archive import DemoArchive
from demo.energy_web import WebDemo
from demo.incidents import IncidentService


class IncidentTests(unittest.TestCase):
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
                route_request = {"incident_ids": [incident["id"]], "start_office_id": office}
                result = service.compare_routes(route_request)
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual(result["inputs"]["jobs"][0]["id"], created["work_id"])
                app.operations.transition(created["work_id"], "cancelled", 1, "operations", note="Cancelled")
                with self.assertRaisesRegex(ValueError, "незавершённые"):
                    service.compare_routes(route_request)
            finally:
                app.close()
