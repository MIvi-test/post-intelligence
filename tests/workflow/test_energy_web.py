import base64
import csv
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from backend.analytics.archive import DemoArchive
from backend.database import Database
from demo.energy_web import WebDemo


ARCHIVE = Path(__file__).resolve().parents[2] / "dataset/pei-demo-2026q3-v1.zip"
MONTHLY = {"mode": "monthly", "office_id": "DEMO-OPS-0012", "start": "2026-08-01", "end": "2026-09-01",
           "reference_start": "2025-08-01", "reference_end": "2025-09-01"}


class WebImportTest(unittest.TestCase):
    def test_working_office_diagnosis_reads_only_confirmed_complete_days(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            self.addCleanup(app.close)
            office = app.create_office({"code": "TEST-DAILY", "name": "Суточный учёт",
                "region_id": "RU-NGR", "type": "postal_office"})["office"]
            selection = {"office_id": office["id"], "resource": "electricity",
                         "start": "2026-08-01", "end": "2026-08-04"}
            app.office_ledger({**selection, "serial": "DAY-METER", "rate": "7.50",
                               "installed_at": "2026-08-01", "tariff_start": "2026-08-01",
                               "tariff_end": "2027-01-01"}, "configure")
            meter = app.office_ledger(selection)["meters"][0]["id"]
            readings = [{"meter_id": meter, "measured_at": f"2026-08-{day:02d}T00:00",
                         "value": value, "unit": "kWh"}
                        for day, value in [(1, "100"), (2, "140"), (4, "240")]]
            preview = app.office_ledger({**selection, "readings": readings}, "preview")
            with patch.object(archive, "rows", side_effect=AssertionError("unexpected archive read")):
                self.assertEqual(app.daily_diagnosis(selection)["observed_days"], 0)
                app.office_ledger({**selection, "batch_id": preview["batch_id"]}, "confirm")
                result = app.daily_diagnosis(selection)
            self.assertEqual(result["observed_days"], 1)
            self.assertEqual(result["source"]["data_origin"], "confirmed_ledger")
            self.assertEqual(result["analysis"]["days"][0]["observed"], 40)

    def test_working_ledger_repeated_batch_and_conflicting_value(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            self.addCleanup(app.close)
            office = app.create_office({"code": "TEST-C03", "name": "Проверка показаний",
                "region_id": "RU-NGR", "type": "postal_office"})["office"]
            selection = {"office_id": office["id"], "resource": "electricity",
                         "start": "2026-08-01", "end": "2026-09-01"}
            app.office_ledger({**selection, "serial": "C03-METER", "rate": "7.50",
                               "installed_at": "2026-08-01", "tariff_start": "2026-08-01",
                               "tariff_end": "2027-01-01"}, "configure")
            meter = app.office_ledger(selection)["meters"][0]["id"]
            readings = [{"meter_id": meter, "measured_at": "2026-08-01T00:00",
                         "value": "100", "unit": "kWh"}]
            payload = {**selection, "readings": readings}
            preview = app.office_ledger(payload, "preview")
            receipt = app.office_ledger({**selection, "batch_id": preview["batch_id"]}, "confirm")
            self.assertEqual(receipt["applied"], 1)
            repeat = app.office_ledger(payload, "preview")
            self.assertEqual(repeat["batch_id"], preview["batch_id"])
            self.assertEqual(app.office_ledger({**selection, "batch_id": repeat["batch_id"]}, "confirm"), receipt)
            conflict = app.office_ledger({**selection, "readings": [{**readings[0], "value": "101"}]}, "preview")
            self.assertFalse(conflict["can_confirm"])
            self.assertEqual(conflict["issues"][0]["message"], "conflicting readings")
            blocked = app.office_ledger({**selection, "batch_id": conflict["batch_id"]}, "confirm")
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["applied"], 0)
            saved = app.ledger.readings(meter, confirmed_only=True)
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["value"], "100")

    def test_home_separates_working_ledger_charges_from_archive(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            self.addCleanup(app.close)
            office = app.create_office({"code": "TEST-HOME", "name": "Рабочие начисления",
                "region_id": "RU-NGR", "type": "postal_office"})["office"]
            selection = {"office_id": office["id"], "resource": "electricity",
                         "start": "2026-08-01", "end": "2026-09-01"}
            query = {key: [value] for key, value in {**selection,
                "reference_start": "2025-08-01", "reference_end": "2025-09-01"}.items()}
            app.office_ledger({**selection, "serial": "MONTH-METER", "rate": "7.50",
                               "installed_at": "2026-08-01", "tariff_start": "2026-08-01",
                               "tariff_end": "2027-01-01", "vat_included": True}, "configure")
            meter = app.office_ledger(selection)["meters"][0]["id"]
            readings = [{"meter_id": meter, "measured_at": f"{day}T00:00",
                         "value": value, "unit": "kWh"}
                        for day, value in [("2026-08-01", "100"), ("2026-09-01", "140")]]
            preview = app.office_ledger({**selection, "readings": readings}, "preview")
            self.assertIsNone(app.home_summary(query)["working_current"]["amount_rub"])
            app.office_ledger({**selection, "batch_id": preview["batch_id"]}, "confirm")
            report = app.home_summary(query)
            self.assertIsNone(report["current"]["amount_rub"])
            self.assertEqual(report["working_current"]["amount_rub"], 300)
            self.assertEqual(report["working_current"]["covered"], 1)

    def test_geography_import_confirms_full_v2_batch(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            self.addCleanup(app.close)
            csv_text = ("code,name,region_id,address_label,lat,lon,timezone,type\n" +
                        "".join(f"TEST-GEO-{i:04d},Тест {i},RU-NGR,Синтетический адрес {i},"
                                f"58.5,31.2,Europe/Moscow,postal_office\n" for i in range(1200)))
            payload = {"csv": csv_text, "source": {"label": "Синтетический тест",
                       "url": "https://example.org/fixture", "as_of": "2026-09-30"}}
            plan = app.import_geography(payload)
            self.assertEqual(plan["counts"]["create"], 1200)
            result = app.import_geography({**payload, "token": plan["token"]}, confirm=True)
            self.assertEqual(result["counts"]["create"], 1200)
            self.assertEqual(app.import_geography(payload)["counts"]["unchanged"], 1200)

    def test_pilot_geography_preview_applies_once_and_preserves_provenance(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            self.addCleanup(app.close)
            pilot = {"pilot": "veliky-novgorod"}
            preview = app.import_geography(pilot)
            self.assertEqual(preview["counts"]["create"], 5)
            self.assertEqual(preview["source"]["as_of"], "2026-11-30")
            self.assertFalse(app.road_offices()["offices"])
            with self.assertRaises(ValueError):
                app.import_geography({**pilot, "source": {}})
            result = app.import_geography({**pilot, "token": preview["token"]}, confirm=True)
            self.assertEqual(result["counts"]["create"], 5)
            points = app.road_offices()["offices"]
            self.assertEqual({point["region_id"] for point in points}, {"RU-NGR"})
            self.assertEqual({point["geography_source"]["as_of"] for point in points}, {"2026-11-30"})
            self.assertEqual(app.import_geography(pilot)["counts"]["unchanged"], 5)
            additional = {"pilot": "veliky-novgorod-additional"}
            preview = app.import_geography(additional)
            self.assertEqual(preview["counts"]["create"], 14)
            self.assertEqual(preview["source"]["as_of"], "2026-12-01")
            app.import_geography({**additional, "token": preview["token"]}, confirm=True)
            self.assertEqual(len(app.road_offices()["offices"]), 19)

    def test_demo_geography_seed_preserves_existing_card(self):
        with DemoArchive(ARCHIVE) as archive, patch.dict("os.environ", {"PEI_OSM_TILE_URL": ""}):
            app = WebDemo(archive, demo_users=True)
            self.addCleanup(app.close)
            roads = app.road_offices()
            self.assertEqual(len(roads["offices"]), 19)
            self.assertIsNone(roads["tile_url"])
            office = app.registry.find_by_code("173002")
            edited = app.registry.update(office["id"], {"name": "Проверенное отделение"}, office["version"], "test")
            app.geography_import.seed_demo()
            self.assertEqual(app.registry.get(office["id"]), edited)
            self.assertEqual(len(app.road_offices()["offices"]), 19)

    def test_forecast_options_use_current_registry_scope(self):
        app = WebDemo.__new__(WebDemo)
        app.archive = SimpleNamespace(offices={"office": SimpleNamespace(group_id="old", region_id="old")})
        app.office_simulation = SimpleNamespace(date_min="2025-01-01", date_max="2026-01-01")
        rows = [{"id": "office", "code": "1", "name": "Office", "address_label": "Address",
                 "region_id": "new-region", "group_id": "new-group", "timezone": "Europe/Moscow"}]
        with patch.object(app, "_scoped_offices", return_value=rows) as scoped:
            office, = app.simulation_office_options()["offices"]
        scoped.assert_called_once_with("energy.read")
        self.assertEqual((office["region_id"], office["group_id"]), ("new-region", "new-group"))

    def test_aging_scope_uses_only_permitted_registry_offices(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo.__new__(WebDemo)
            app.archive = archive
            from demo.simulation_office import OfficeSimulation
            app.office_simulation = OfficeSimulation(archive)
            office_id = MONTHLY["office_id"]
            rows = [{"id": office_id, "region_id": "current-region", "group_id": "current-group"}]
            with patch.object(app, "_scoped_offices", return_value=rows):
                result = app.simulate_aging({"extra_years": 5, "scope": {"group_id": "current-group"}})
                with self.assertRaises(ValueError):
                    app.simulate_aging({"extra_years": 5, "scope": {"group_id": "other-group"}})
            self.assertEqual(result["scope"]["office_ids"], [office_id])
            assets = result["baseline"]["state"]["inputs"]["assets"]
            self.assertTrue(assets)
            self.assertEqual({asset["office_id"] for asset in assets}, {office_id})
            self.assertEqual(result["sources"][0]["table"], "assets.csv")
            self.assertEqual(result["variant"]["state"]["inputs"]["assets"][0]["age_years"], assets[0]["age_years"] + 5)

    def test_modernization_scope_replaces_oldest_in_selected_office(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo.__new__(WebDemo)
            app.archive = archive
            from demo.simulation_office import OfficeSimulation
            app.office_simulation = OfficeSimulation(archive)
            office_id = MONTHLY["office_id"]
            with patch.object(app, "_scoped_offices", return_value=[{"id": office_id, "region_id": "r", "group_id": "g"}]):
                result = app.simulate_modernization({"date": "2026-07-02", "capex": 123, "scope": {"region_id": "r"}})
            assets = result["baseline"]["state"]["inputs"]["assets"]
            self.assertEqual(result["selected_asset"], sorted(assets, key=lambda a: (-a["age_years"], a["id"]))[0])
            self.assertEqual(result["scope"]["office_ids"], [office_id])
            self.assertEqual(result["variant"]["state"]["data"]["replacements"][0]["id"], result["selected_asset"]["id"])

    def test_crisis_scope_uses_selected_incidents(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo.__new__(WebDemo)
            app.archive = archive
            with patch.object(app, "_scoped_offices", return_value=[{"id": "DEMO-OPS-0001", "region_id": "r", "group_id": "g"}]):
                result = app.simulate_crisis({"delivery_hour": 4, "scope": {"region_id": "r"}})
            backlog = result["baseline"]["state"]["data"]["events"]["backlog"]
            self.assertTrue(backlog)
            self.assertEqual({row["office_id"] for row in backlog}, {"DEMO-OPS-0001"})
            self.assertEqual(result["scope"]["incident_count"], len(backlog))
            self.assertEqual(result["sources"][0]["table"], "incidents.csv")

    def test_staffing_scope_uses_selected_assets_in_both_scenarios(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo.__new__(WebDemo)
            app.archive = archive
            from demo.simulation_office import OfficeSimulation
            app.office_simulation = OfficeSimulation(archive)
            office_id = MONTHLY["office_id"]
            with patch.object(app, "_scoped_offices", return_value=[{"id": office_id, "region_id": "r", "group_id": "g"}]):
                result = app.simulate_staffing({"crews": 5, "arrival_rate": 2, "scope": {"group_id": "g"}})
            baseline = result["baseline"]["state"]["inputs"]
            variant = result["variant"]["state"]["inputs"]
            self.assertTrue(baseline["assets"])
            self.assertEqual({asset["office_id"] for asset in baseline["assets"]}, {office_id})
            self.assertEqual(baseline["assets"], variant["assets"])
            self.assertEqual((baseline["planned"], variant["planned"]), (2, 2))

    def test_recovery_scope_uses_paired_archive_sample(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo.__new__(WebDemo)
            app.archive = archive
            params = {"seed": 183, "n": 30, "delay": 1, "sla": 2,
                      "budget": 250, "scope": {"region_id": "r"}}
            with patch.object(app, "_scoped_offices", return_value=[{"id": "DEMO-OPS-0001", "region_id": "r", "group_id": "g"}]):
                result = app.simulate_recovery(params)
                again = app.simulate_recovery(params)
            self.assertTrue(result["sample"])
            self.assertEqual({row["office_id"] for row in result["sample"]}, {"DEMO-OPS-0001"})
            self.assertEqual(result["scope"]["incident_count"], len(result["sample"]))
            self.assertEqual(result["metrics"], again["metrics"])
            self.assertEqual(result["metrics"]["restoration"]["delta"]["mean"], 1)

    def test_simulation_scope_enforces_actor_filters(self):
        from demo.access import Actor
        from demo.energy_web import REQUEST_ACTOR
        app = WebDemo.__new__(WebDemo)
        app.archive = SimpleNamespace(offices={"mine": object(), "other": object()})
        rows = [{"id": "mine", "region_id": "r", "group_id": "g"},
                {"id": "other", "region_id": "r", "group_id": "g"}]
        def page(*, limit, offset=0, scope_id=None, scope_region=None):
            filtered = [row for row in rows if (scope_id is None or row["id"] == scope_id)
                        and (scope_region is None or row["region_id"] == scope_region)]
            return filtered[offset:offset + limit]
        app.registry = SimpleNamespace(list_offices=page)
        token = REQUEST_ACTOR.set(Actor("user", "employee", office_id="mine"))
        try:
            self.assertEqual([row["id"] for row in app._simulation_scope_offices({"group_id": "g"})], ["mine"])
            with self.assertRaises(ValueError):
                app._simulation_scope_offices({"region_id": "other-region"})
            REQUEST_ACTOR.set(Actor("user", "unknown"))
            with self.assertRaises(PermissionError):
                app._simulation_scope_offices({"group_id": "g"})
        finally:
            REQUEST_ACTOR.reset(token)

    def test_create_office_resolves_verified_address_and_preserves_source(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            self.addCleanup(app.close)
            payload = {
                "code": "TEST-OPS-173000", "name": "Проверка", "region_id": "RU-NGR",
                "address_label": "Великий Новгород, Дворцовая улица, 2/1",
                "type": "postal_office", "source_url": "https://example.org/office",
            }
            match = app.registry_geocode(payload)["match"]
            office = app.create_office(payload)["office"]
            self.assertEqual(office["lat"], match["lat"])
            self.assertEqual(office["geography_source"], match["source"])
            self.assertEqual(office["source_url"], payload["source_url"])
            self.assertTrue(app.registry_configuration()["groups"])

            updated = app.update_office({
                "id": office["id"], "expected_version": office["version"],
                "changes": {"address_label": "Великий Новгород, Дворцовая улица, 999"},
            })["office"]
            self.assertIsNone(updated["lat"])
            self.assertNotIn("geography_source", updated)
            self.assertEqual(updated["source_url"], payload["source_url"])

    def test_external_address_choice_persists_attribution_and_is_bound_to_address(self):
        candidate = {"lat": "57.6", "lon": "39.8", "label": "Проверяемый адрес",
                     "source": {"label": "OpenStreetMap · Nominatim", "url": "https://www.openstreetmap.org/copyright",
                                "as_of": "2026-11-30"}}
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            self.addCleanup(app.close)
            payload = {"code": "TEST-OPS-GEOCODE", "name": "Проверка", "region_id": "R01", "address_label": "Улица, 20",
                       "type": "postal_office"}
            with patch("demo.energy_web.address_candidates", return_value=[candidate]):
                result = app.registry_geocode({**payload, "search": True})
            token = result["candidates"][0]["token"]
            with self.assertRaises(ValueError):
                app.create_office({**payload, "address_label": "Улица, 21", "geocode_token": token})
            office = app.create_office({**payload, "geocode_token": token})["office"]
            self.assertEqual(office["lat"], candidate["lat"])
            self.assertEqual(office["geography_source"], candidate["source"])

    def test_archive_estimate_distinguishes_unmetered_water_and_inapplicable_heat(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            self.addCleanup(app.close)
            selection = {**MONTHLY, "office_id": "DEMO-OPS-0044", "include_archive_estimate": True}
            water = app.demo({**selection, "resource": "water"})
            self.assertEqual(water["reason"], "no_primary_cumulative_meter")
            estimate = water["archive_estimate"]
            self.assertEqual(estimate["source"], "synthetic_monthly_charges")
            self.assertIsNotNone(estimate["current"]["quantity"])
            self.assertIsNotNone(estimate["comparison"]["variable_charge_rub"]["absolute"])
            heat = app.demo({**selection, "resource": "heat"})
            self.assertEqual(heat["reason"], "resource_not_applicable")
            self.assertIsNone(heat["archive_estimate"])

    def test_archive_office_options_include_offices_after_first_registry_page(self):
        office_id = MONTHLY["office_id"]
        registry_rows = [{"id": f"new-office-{index}"} for index in range(500)]
        registry_rows.append({"id": office_id, "code": "0012", "name": "Archive office", "address_label": "Archive address",
                              "region_id": "new-region", "group_id": "new-group", "timezone": "Europe/Moscow"})

        def page(*, limit, offset=0, **scope):
            return registry_rows[offset:offset + limit]

        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            try:
                with patch.object(app.registry, "list_offices", side_effect=page):
                    options = app.simulation_office_options()
                self.assertEqual([office["id"] for office in options["offices"]], [office_id])
                self.assertEqual(options["offices"][0]["code"], "0012")
                self.assertEqual(options["offices"][0]["address_label"], "Archive address")
                self.assertEqual(options["offices"][0]["region_id"], "new-region")
                self.assertEqual(options["offices"][0]["group_id"], "new-group")
            finally:
                app.close()

    def test_uploaded_interval_crossing_report_start_counts_only_its_overlap(self):
        source = ("meter_id,measured_at,value,unit,interval_start\n"
                  "DEMO-OPS-0012/electricity/hourly-demo,2026-07-06T00:30:00+03:00,4,kWh,2026-07-05T23:30:00+03:00\n")
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            try:
                staged = app.preview({"mode": "hourly", "office_id": "DEMO-OPS-0012", "start": "2026-07-06",
                                      "end": "2026-07-07", "file": {"name": "intervals.csv",
                                      "content_base64": base64.b64encode(source.encode()).decode()}})
                result = app.confirm({"token": staged["token"]})
                self.assertEqual(result["receipt"]["applied"], 1)
                self.assertEqual(result["report"]["accounting"]["observed_quantity_subtotal"], "2")
                self.assertTrue(result["report"]["accounting"]["estimated"])
                self.assertEqual(result["report"]["analytics_input"]["stored_period_intervals"], 1)
                content, _ = app.export_import(staged["token"], "csv")
                exported, = csv.DictReader(content.decode("utf-8-sig").splitlines())
                self.assertEqual(exported["estimated"], "True")
            finally:
                app.close()

    def test_uploaded_rows_require_confirmation_and_keep_provenance(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            try:
                example = app.preview(MONTHLY)
                data = app.sample(example["token"]) + "unknown,2026-08-02T00:00:00+03:00,5,kWh,\n"
                staged = app.preview({**MONTHLY, "file": {
                    "name": "readings.csv", "content_base64": base64.b64encode(data.encode()).decode(),
                }})
                token = staged["token"]
                self.assertEqual(staged["candidates"], 4)
                self.assertEqual(staged["issues"][0]["line"], 6)
                blocked = app.confirm({"token": token})
                self.assertIsNone(blocked["report"])
                self.assertEqual(blocked["receipt"]["applied"], 0)
                complete = app.confirm({"token": token, "partial": True})
                self.assertEqual(complete["receipt"]["applied"], 4)
                self.assertEqual(complete["report"]["source"]["data_origin"], "uploaded_unverified")
                self.assertEqual(str(complete["report"]["current"]["quantity"]), "520.126072")
                repeated = app.confirm({"token": token, "partial": True})
                self.assertTrue(repeated["receipt"]["replayed"])
                self.assertEqual(repeated["report"], complete["report"])
            finally:
                app.close()

    def test_confirmed_import_and_report_survive_restart(self):
        database = Database().temporary()
        self.addCleanup(database.drop)
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive, database)
            try:
                preview = app.preview(MONTHLY)
                token = preview["token"]
                self.assertEqual(app.saved_imports(MONTHLY["office_id"])["imports"], [])
                result = app.confirm({"token": token})
                self.assertEqual(result["receipt"]["applied"], 4)
            finally:
                app.close()
            app = WebDemo(archive, database)
            try:
                summary, = app.saved_imports(MONTHLY["office_id"])["imports"]
                self.assertEqual(summary["token"], token)
                self.assertEqual(summary["applied"], 4)
                restored = app.saved_import(token)
                self.assertEqual(restored["report"]["current"]["quantity"], "520.126072")
                self.assertTrue(app.confirm({"token": token})["receipt"]["replayed"])
                self.assertEqual(app.confirm({"token": token})["report"], restored["report"])
            finally:
                app.close()

    def test_manual_monthly_readings_and_scoped_report_export(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            try:
                data = {**MONTHLY, "resource": "gas", "office_id": "DEMO-OPS-0001"}
                options = app.reading_options({key: [value] for key, value in data.items()})
                self.assertEqual(options["resource"], "gas")
                self.assertEqual(options["meters"][0]["boundaries"], [
                    "2025-08-01T00:00:00", "2025-09-01T00:00:00",
                    "2026-08-01T00:00:00", "2026-09-01T00:00:00",
                ])
                sample = app.preview(data)
                self.assertEqual(sample["candidates"], 4)
                rows = [{key: row[key] for key in ("meter_id", "measured_at", "value", "unit")}
                        for row in sample["rows"]]
                token = app.preview({**data, "readings": rows})["token"]
                result = app.confirm({"token": token})
                self.assertEqual(result["receipt"]["applied"], 4)
                self.assertEqual(result["report"]["resource"], "gas")
                self.assertEqual(result["report"]["source"]["readings"], "manual_cumulative_registers")
                content, _ = app.export_import(token, "csv")
                self.assertIn(",gas,m3,RUB,", content.decode("utf-8-sig"))
                content, _ = app.export_import(token, "xlsx")
                with ZipFile(BytesIO(content)) as archive_file:
                    self.assertIn("xl/workbook.xml", archive_file.namelist())
            finally:
                app.close()

    def test_admin_can_import_and_office_manager_can_save_archive_receipt(self):
        from demo.access import Actor
        from demo.energy_web import REQUEST_ACTOR

        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            self.addCleanup(app.close)
            selection = {**MONTHLY, "office_id": "DEMO-OPS-0001", "resource": "electricity"}
            token = REQUEST_ACTOR.set(Actor("admin", "admin"))
            try:
                status = app.office_ledger(selection)
                self.assertEqual(status["receipt_resources"], ["electricity", "gas"])
                self.assertTrue(status["can_import"])
                self.assertFalse(status["can_approve"])
                self.assertFalse(status["can_configure"])
                options = app.reading_options({key: [value] for key, value in selection.items()})
                self.assertTrue(options["meters"])
                preview = app.preview(selection)
                self.assertTrue(preview["rows"])
                payload = {**selection, "amount_basis": "total", "quantity": "200",
                           "amount_rub": "2000", "confirmed": True, "request_id": "b" * 32}
                with self.assertRaises(PermissionError):
                    app.office_ledger(payload, "receipt-compare")
                manager = REQUEST_ACTOR.set(Actor("manager", "office_manager", office_id=selection["office_id"]))
                try:
                    result = app.office_ledger(payload, "receipt-compare")["receipt"]
                    comparison = result["comparison"]
                    self.assertEqual(comparison["source"]["dataset_id"], "pei-demo-2026q3-v1")
                    self.assertEqual(comparison["variable_charge_rub"], "1923.14")
                    self.assertEqual(app.office_ledger(payload, "receipt-compare")["receipt"], result)
                    self.assertEqual(app.ledger.meters(selection["office_id"]), [])
                finally:
                    REQUEST_ACTOR.reset(manager)
            finally:
                REQUEST_ACTOR.reset(token)
