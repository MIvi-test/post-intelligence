from contextlib import closing
from unittest import TestCase

from backend.database import Database
from demo.office_registry import OfficeConflict, OfficeNotFound, OfficeRegistry
from demo.access import Actor
from demo.energy_web import REQUEST_ACTOR, WebDemo


OFFICE = {
    "id": "OPS-001",
    "code": "001",
    "name": "Тестовое отделение",
    "address_label": "Улица Морская",
    "region_id": "R1",
    "group_id": "R1/city",
    "type": "city",
    "area_m2": "100.00",
    "heated_area_m2": "90.25",
    "floors": 2,
    "timezone": "Europe/Moscow",
    "schedule": "09:00–18:00",
    "responsible_role": "operator",
}


class OfficeRegistryTest(TestCase):
    def setUp(self):
        self.database = Database().temporary()
        self.addCleanup(self.database.drop)

    def test_archived_passport_is_read_only_until_authorized_separate_restore(self):
        with closing(OfficeRegistry(self.database)) as registry:
            registry.create(OFFICE, "operator")
            app = WebDemo.__new__(WebDemo)
            app.registry = registry
            update = lambda changes, version=2: app.update_office({
                "id": "OPS-001", "expected_version": version, "changes": changes,
            })
            registry.update("OPS-001", {"status": "archived"}, 1, "operator")
            for changes in ({"name": "Новое имя"}, {"status": "active", "name": "Новое имя"}, {}):
                with self.assertRaises(ValueError):
                    update(changes)
            for actor in (Actor("manager", "office_manager", office_id="OPS-001"),
                          Actor("regional", "regional_manager", region_id="R2")):
                token = REQUEST_ACTOR.set(actor)
                try:
                    with self.assertRaises(PermissionError):
                        update({"status": "active"})
                finally:
                    REQUEST_ACTOR.reset(token)
            token = REQUEST_ACTOR.set(Actor("regional", "regional_manager", region_id="R1"))
            try:
                with self.assertRaises(OfficeConflict):
                    update({"status": "active"}, 1)
                restored = update({"status": "active"})["office"]
                self.assertEqual((restored["status"], restored["version"], restored["name"]),
                                 ("active", 3, OFFICE["name"]))
                self.assertEqual([row["status"] for row in registry.history("OPS-001")],
                                 ["active", "archived", "active"])
            finally:
                REQUEST_ACTOR.reset(token)

    def test_seed_is_idempotent_and_revisions_survive_restart(self):
        with closing(OfficeRegistry(self.database)) as registry:
            self.assertEqual(registry.seed([OFFICE], "snapshot"), 1)
            stored = registry.update("OPS-001", {"name": "Новое название"}, 1, "operator")
            self.assertEqual(stored["version"], 2)

        with closing(OfficeRegistry(self.database)) as registry:
            self.assertEqual(registry.seed([OFFICE], "snapshot"), 0)
            stored = registry.get("OPS-001")
            self.assertEqual(stored["name"], "Новое название")
            self.assertEqual(stored["area_m2"], "100")
            version2, version1 = registry.history("OPS-001")
            self.assertEqual(version2["actor"], "operator")
            self.assertEqual(version1["valid_until"], version2["valid_from"])
            self.assertEqual(version1["name"], "Тестовое отделение")
            self.assertIsNone(version2["valid_until"])

    def test_search_filters_archive_and_stale_update(self):
        with closing(OfficeRegistry(self.database)) as registry:
            registry.create(OFFICE, "operator")
            registry.create({**OFFICE, "id": "OPS-002", "code": "002", "region_id": "R2"}, "operator")
            self.assertEqual(registry.count_offices(query="морская ОТДЕЛЕНИЕ", kind="city"), 2)
            self.assertEqual(registry.list_offices(region_id="R1", limit=1)[0]["id"], "OPS-001")
            self.assertEqual(registry.list_offices(limit=1, offset=1)[0]["id"], "OPS-002")

            registry.update("OPS-001", {"status": "archived"}, 1, "operator")
            with self.assertRaises(OfficeConflict):
                registry.update("OPS-001", {"name": "Устаревшее изменение"}, 1, "operator")
            self.assertEqual(registry.count_offices(), 1)
            self.assertEqual(registry.count_offices(include_archived=True), 2)
            self.assertEqual(registry.list_offices(status="archived")[0]["id"], "OPS-001")

    def test_group_filter_matches_pages_count_export_and_scope(self):
        with closing(OfficeRegistry(self.database)) as registry:
            for i, region, group in [(1, "R1", "shared"), (2, "R1", "shared"),
                                     (3, "R1", "other"), (4, "R2", "shared")]:
                registry.create({**OFFICE, "id": f"OPS-{i:03}", "code": f"{i:03}",
                                 "region_id": region, "group_id": group}, "operator")
            filters = dict(query="", region_id=None, group_id="shared", kind=None,
                           include_archived=False, status=None, scope_region="R1")
            self.assertEqual(registry.count_offices(**filters), 2)
            self.assertEqual([registry.list_offices(**filters, limit=1, offset=i)[0]["id"]
                              for i in range(2)], ["OPS-001", "OPS-002"])
            self.assertEqual([row["id"] for row in registry.export_offices(**filters)],
                             ["OPS-001", "OPS-002"])
            self.assertEqual(registry.count_offices(**{**filters, "scope_id": "OPS-004"}), 0)

    def test_validates_dimensions_timezone_and_identity(self):
        with closing(OfficeRegistry(self.database)) as registry:
            with self.assertRaises(ValueError):
                registry.create({**OFFICE, "heated_area_m2": "101"}, "operator")
            with self.assertRaises(ValueError):
                registry.create({**OFFICE, "timezone": "../Europe/Moscow"}, "operator")
            with self.assertRaises(ValueError):
                registry.create({**OFFICE, "floors": "1.5"}, "operator")

            registry.create(OFFICE, "operator")
            with self.assertRaises(OfficeConflict):
                registry.create({**OFFICE, "id": "OPS-002"}, "operator")
            with self.assertRaises(OfficeNotFound):
                registry.get("not-found")
            self.assertEqual(len(registry.history("OPS-001")), 1)

    def test_receipt_picker_lists_only_working_offices_in_scope(self):
        with closing(OfficeRegistry(self.database)) as registry:
            registry.create(OFFICE, "operator")
            registry.create({**OFFICE, "id": "OPS-002", "code": "002"}, "operator")
            registry.update("OPS-002", {"status": "archived"}, 1, "operator")
            registry.seed([{**OFFICE, "id": "OPS-003", "code": "003"}], "fixture")
            app = WebDemo.__new__(WebDemo)
            app.registry = registry
            query = {"working_only": ["1"], "include_archived": ["1"]}
            self.assertEqual(app.registry_list(query)["total"], 1)
            self.assertEqual([row["id"] for row in app.registry_list(query)["offices"]], ["OPS-001"])
            token = REQUEST_ACTOR.set(Actor("employee", "employee", office_id="OPS-003"))
            try:
                self.assertEqual(app.registry_list(query), {"offices": [], "total": 0})
            finally:
                REQUEST_ACTOR.reset(token)


    def test_short_russian_office_code_finds_zero_padded_demo_code(self):
        with closing(OfficeRegistry(self.database)) as registry:
            registry.seed([{**OFFICE, "id": "DEMO-OPS-0142", "code": "DEMO-OPS-0142"},
                           {**OFFICE, "id": "DEMO-OPS-01420", "code": "DEMO-OPS-01420"}], "fixture")
            self.assertEqual([row["id"] for row in registry.list_offices(query="ОПС-142")], ["DEMO-OPS-0142"])
            self.assertEqual(registry.count_offices(query="ОПС-142"), 1)
