from base64 import b64encode
from contextlib import closing
from datetime import date
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase

from PIL import Image

from backend.analytics.model import Observation, Office
from backend.database import Database
from demo.office_registry import OfficeConflict, OfficeNotFound, OfficeRegistry
from demo.access import Actor, AuthStore
from demo.energy_web import REQUEST_ACTOR, WebDemo
from demo.operations import OperationsStore
from demo.savings_verification import SavingsVerification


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
            app.auth = None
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

    def test_passport_responsible_and_photo_enforce_office_scope(self):
        with (closing(OfficeRegistry(self.database)) as registry,
              closing(AuthStore(self.database)) as auth,
              closing(OperationsStore(self.database)) as operations):
            registry.create(OFFICE, "operator")
            registry.create({**OFFICE, "id": "OPS-002", "code": "002"}, "operator")
            auth.create_user("operator", "test-password-123", "employee", office_id="OPS-001")
            auth.create_user("outside", "test-password-123", "employee", office_id="OPS-002")
            app = WebDemo.__new__(WebDemo)
            app.registry, app.auth, app.operations = registry, auth, operations
            with Image.new("RGB", (20, 10)) as image, BytesIO() as data:
                image.save(data, format="PNG")
                photo = {"office_id": "OPS-001", "photo_base64": b64encode(data.getvalue()).decode(),
                         "expected_photo_id": None}
            with self.subTest("manager"):
                token = REQUEST_ACTOR.set(Actor("manager", "office_manager", office_id="OPS-001"))
                try:
                    self.assertEqual(app.office_card("OPS-001")["responsible_candidates"], ["operator"])
                    update = {"id": "OPS-001", "expected_version": 1,
                              "changes": {"responsible_login": "outside"}}
                    with self.assertRaises(ValueError):
                        app.update_office(update)
                    update["changes"] = {"responsible_login": "operator", "responsible_name": "Иван Иванов"}
                    card = app.update_office(update)
                    self.assertEqual(card["history"][0]["responsible_login"], "operator")
                    self.assertEqual(app.office_passport("OPS-001")["office"]["responsible_name"], "Иван Иванов")
                    photo_id = app.upload_office_photo(photo)["photo_id"]
                    self.assertEqual(app.office_card("OPS-001")["photo_id"], photo_id)
                    with Image.open(BytesIO(app.office_photo("OPS-001", photo_id))) as saved:
                        self.assertEqual((saved.format, saved.size), ("JPEG", (20, 10)))
                    with self.assertRaises(OfficeConflict):
                        app.upload_office_photo(photo)
                finally:
                    REQUEST_ACTOR.reset(token)
            token = REQUEST_ACTOR.set(Actor("outside", "employee", office_id="OPS-002"))
            try:
                with self.assertRaises(PermissionError):
                    app.office_photo("OPS-001", photo_id)
                with self.assertRaises(PermissionError):
                    app.upload_office_photo(photo)
            finally:
                REQUEST_ACTOR.reset(token)

    def test_builtin_dictionaries_feed_work_generation_and_validate_resource_codes(self):
        with closing(OfficeRegistry(self.database)) as registry:
            registry.create(OFFICE, "operator")
            app = WebDemo.__new__(WebDemo)
            app.registry = registry
            dictionaries = {row["key"]: row for row in registry.configuration()["dictionaries"]}
            for key, code, label in (("office_types", "hub", "Узел"),
                                     ("equipment_types", "filter", "Фильтр"),
                                     ("work_types", "audit", "Аудит")):
                entry = dictionaries[key]
                app.save_registry_dictionary({**entry, "expected_version": entry["version"],
                                              "options": {**entry["options"], code: label},
                                              "option_order": [*entry["option_order"], code]})
                self.assertEqual(registry.dictionary_options(key)[code], label)
            self.assertEqual(registry.update("OPS-001", {"type": "hub"}, 1, "operator")["type"], "hub")
            entry = dictionaries["resource_names"]
            request = {**entry, "expected_version": entry["version"],
                       "options": {**entry["options"], "water": "Холодная вода"}}
            app.save_registry_dictionary(request)
            self.assertEqual(registry.dictionary_options("resource_names")["water"], "Холодная вода")
            with self.assertRaises(ValueError):
                app.save_registry_dictionary({**request, "expected_version": 2,
                                              "options": {**request["options"], "oil": "Масло"}})
            with (closing(OperationsStore(self.database, configured_work_types=lambda:
                                          registry.dictionary_options("work_types"))) as operations,
                  closing(SavingsVerification(self.database)) as savings):
                app.operations = operations
                app.savings_verification = savings
                work = {"office_id": "OPS-001", "work_type": "audit", "title": "Аудит",
                        "planned_at": "2026-08-01T10:00", "due_at": "2026-08-01T11:00"}
                self.assertEqual(app.create_work(work)["work"]["work_type"], "audit")
                app.create_template({"office_id": "OPS-001", "work_type": "audit", "title": "Аудит",
                                     "frequency": "monthly", "starts_on": "2026-08-01",
                                     "time_of_day": "10:00", "duration_minutes": 60})
                span = {"office_id": "OPS-001", "start": "2026-09-01", "end": "2026-10-01"}
                plan = app.preview_generated_work(span)
                self.assertEqual(plan["count"], 1)
                result = app.generate_work({**span, "token": plan["token"]})
                self.assertEqual(result["created"][0]["work_type"], "audit")

    def test_comparison_keeps_area_and_visitor_coverage_independent(self):
        with closing(OfficeRegistry(self.database)) as registry:
            ids = ["OPS-001", "OPS-002"]
            registry.seed([OFFICE, {**OFFICE, "id": ids[1], "code": "002"}], "fixture")
            offices = {key: Office(key, "R1", "group", "urban", "central", Decimal(100), None, "point", "UTC")
                       for key in ids}
            start, second, end = [date(2026, 8, day) for day in (1, 2, 3)]

            def observation(key, day, visitors):
                return Observation(key, day, "electricity", "kWh", Decimal(50), None,
                                   "modeled", None, Decimal(8), visitors)

            rows = [observation(ids[0], start, 20), observation(ids[0], second, 5),
                    observation(ids[1], start, None), observation(ids[1], second, 0)]
            app = WebDemo.__new__(WebDemo)
            app.registry = registry
            app.archive = SimpleNamespace(resources={"electricity": "kWh"}, offices=offices, start=start, end=end,
                                          applicable=lambda *_: ids, daily=lambda *_: rows)
            payload = {"office_ids": ids, "resource": "electricity",
                       "start": start.isoformat(), "end": end.isoformat()}
            first, second_office = app.compare_office_intensity(payload)["offices"]
            self.assertEqual((first["per_square_meter"], first["per_visitor"], first["visitor_matched_days"]), (1, 4, 2))
            self.assertEqual((second_office["per_square_meter"], second_office["per_visitor"],
                              second_office["visitor_matched_days"]), (1, None, 1))
            rows[2] = observation(ids[1], start, 0)
            zero = app.compare_office_intensity(payload)["offices"][1]
            self.assertEqual((zero["per_visitor"], zero["visitor_matched_days"]), (None, 2))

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
