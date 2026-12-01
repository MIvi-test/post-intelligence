import unittest
from contextlib import closing
from datetime import datetime, timezone

from backend.database import Database
from demo.operations import OperationsStore, WorkConflict


class OperationsTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 28, 8, tzinfo=timezone.utc)
        self.database = Database().temporary()
        self.addCleanup(self.database.drop)

    def open_store(self):
        return closing(OperationsStore(self.database, clock=lambda: self.now))

    def test_create_request_replays_after_reopen_and_rejects_changed_inputs(self):
        payload = {
            "office_id": "A", "work_type": "repair", "title": "Проверка счётчика",
            "planned_at": "2026-11-28T09:00:00+03:00", "due_at": "2026-11-28T12:00:00+03:00",
            "request_id": "93720d3a-6303-4f0d-89b0-ba4a20d32bb0",
        }
        with self.open_store() as store:
            created = store.create_work(payload, "operator")
        with self.open_store() as store:
            self.assertEqual(store.create_work(payload, "operator")["id"], created["id"])
            with self.assertRaises(WorkConflict):
                store.create_work({**payload, "title": "Другая работа"}, "operator")
            self.assertEqual(len(store.list_work(office_id="A")), 1)

    def test_network_calendar_limits_rows_to_actor_scope(self):
        from pathlib import Path
        from backend.analytics.archive import DemoArchive
        from demo.access import Actor
        from demo.energy_web import REQUEST_ACTOR, WebDemo

        path = Path(__file__).resolve().parents[2] / "dataset" / "pei-demo-2026q3-v1.zip"
        with DemoArchive(path) as archive:
            app = WebDemo(archive, database=self.database)
            try:
                offices = app.operations_offices()["offices"][:2]
                self.assertEqual(len(offices), 2)
                for office in offices:
                    app.operations.create_work({"office_id": office["id"], "work_type": "repair", "title": "Проверка",
                                                "planned_at": "2026-11-28T09:00:00+03:00",
                                                "due_at": "2026-11-28T12:00:00+03:00"}, "operator")
                query = {"start": ["2026-11-28"], "end": ["2026-11-29"]}
                self.assertEqual(len(app.work_list(query)["works"]), 2)
                token = REQUEST_ACTOR.set(Actor("employee", "employee", office_id=offices[0]["id"]))
                try:
                    result = app.work_list(query)["works"]
                    self.assertEqual([row["office_id"] for row in result], [offices[0]["id"]])
                    with self.assertRaises(PermissionError):
                        app.work_list({**query, "office_id": [offices[1]["id"]]})
                finally:
                    REQUEST_ACTOR.reset(token)
            finally:
                app.close()

    def test_work_transitions_history_and_calendar_indicators(self):
        with self.open_store() as store:
            work = store.create_work({
                "office_id": "A", "work_type": "repair", "title": "Осмотр отопления",
                "planned_at": "2026-11-28T09:00:00+03:00", "due_at": "2026-11-28T12:00:00+03:00",
            }, "operator")
            self.assertTrue(work["due_soon"])
            self.assertTrue(store.get_work(work["id"], as_of="2026-11-28T10:00:00Z")["overdue"])
            self.assertEqual(len(store.list_work(start="2026-11-28", end="2026-11-29", office_id="A")), 1)
            with self.assertRaisesRegex(ValueError, "invalid transition"):
                store.transition(work["id"], "verified", 1, "supervisor")
            with self.assertRaisesRegex(ValueError, "assignee"):
                store.transition(work["id"], "assigned", 1, "supervisor")

            work = store.transition(work["id"], "assigned", 1, "supervisor", assignee="contractor")
            with self.assertRaises(WorkConflict):
                store.transition(work["id"], "accepted", 1, "contractor")
            for status, actor in (("accepted", "contractor"), ("in_progress", "contractor"),
                                  ("completed", "contractor"), ("verified", "supervisor")):
                work = store.transition(work["id"], status, work["version"], actor)
            self.assertFalse(store.get_work(work["id"], as_of="2026-12-01T10:00:00Z")["overdue"])
            self.assertEqual([event["status"] for event in store.history(work["id"])],
                             ["planned", "assigned", "accepted", "in_progress", "completed", "verified"])
            self.assertEqual(store.history(work["id"])[-1]["actor"], "supervisor")

    def test_recurring_edits_and_repeated_generation_survive_reopen(self):
        with self.open_store() as store:
            template = store.create_template({
                "office_id": "A", "work_type": "cleaning", "title": "Уборка",
                "frequency": "monthly", "starts_on": "2026-10-31", "time_of_day": "09:00",
                "timezone": "Europe/Moscow", "duration_minutes": 120,
            }, "operator")
            plan = store.preview_generation("2026-11-01", "2026-12-01", office_id="A")
            self.assertEqual(plan["count"], 1)
            self.assertFalse(store.list_work(office_id="A"))
            task, = store.generate("2026-11-01", "2026-12-01", "operator", office_id="A", token=plan["token"])
            self.assertEqual(store.generate("2026-11-01", "2026-12-01", "operator", office_id="A", token=plan["token"]), [])
            self.assertEqual(task["planned_day"], "2026-11-30")
            future_plan = store.preview_generation("2026-12-01", "2027-01-01", office_id="A")
            changed = store.update_template(
                template["id"], {"time_of_day": "10:00", "effective_on": "2026-11-29"}, 1, "operator",
            )
            self.assertEqual(changed["version"], 2)
            with self.assertRaises(WorkConflict):
                store.generate("2026-12-01", "2027-01-01", "operator", office_id="A", token=future_plan["token"])

        with self.open_store() as store:
            self.assertEqual(store.generate("2026-11-01", "2026-12-01", "operator"), [])
            future, = store.generate("2026-12-01", "2027-01-01", "operator")
            self.assertEqual(future["planned_day"], "2026-12-31")
            self.assertEqual(future["planned_at"], "2026-12-31T07:00:00.000000+00:00")
            self.assertEqual(future["template_version"], 2)
            self.assertEqual(store.get_work(task["id"])["planned_at"], "2026-11-30T06:00:00.000000+00:00")
            self.assertEqual([revision["version"] for revision in store.template_history(template["id"])], [1, 2])

    def test_overdue_work_is_visible_to_assigned_manager(self):
        with self.open_store() as store:
            task = store.create_work({
                "office_id": "A", "work_type": "repair", "title": "Проверка",
                "planned_at": "2026-11-27T08:00:00Z", "due_at": "2026-11-27T10:00:00Z",
                "assignee": "supervisor",
            }, "supervisor")
            notice, = store.notifications("A", "supervisor", can_assign=True)
            self.assertEqual((notice["kind"], notice["work_id"]), ("escalation", task["id"]))
            self.assertEqual(store.notifications("A", "supervisor"), [])
            store.notifications("A", "supervisor", can_assign=True, read_id=notice["id"])
            self.assertEqual(store.notifications("A", "supervisor", can_assign=True), [])
