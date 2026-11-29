from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from demo.office_registry import OfficeConflict, OfficeNotFound, OfficeRegistry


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

    def test_seed_is_idempotent_and_revisions_survive_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "registry.sqlite"
            with closing(OfficeRegistry(path)) as registry:
                self.assertEqual(registry.seed([OFFICE], "snapshot"), 1)
                stored = registry.update("OPS-001", {"name": "Новое название"}, 1, "operator")
                self.assertEqual(stored["version"], 2)

            with closing(OfficeRegistry(path)) as registry:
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
        with closing(OfficeRegistry(":memory:")) as registry:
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

    def test_validates_dimensions_timezone_and_identity(self):
        with closing(OfficeRegistry(":memory:")) as registry:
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
