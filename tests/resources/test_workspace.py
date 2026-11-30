import unittest
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from backend.database import Database
from backend.resources.accounting import Meter, Reading
from backend.resources.billing import TariffVersion
from backend.resources.repository import RegisteredMeter, ResourceStore
from backend.resources.service import calculate_charges, register_tariff
from demo.office_energy import change_tariff, configure


def utc(day):
    return datetime(2026, 8, day, tzinfo=timezone.utc)


class WorkspaceTest(unittest.TestCase):
    def test_office_tariff_correction_keeps_old_calculation(self):
        office = {"id": "A", "timezone": "Etc/UTC"}
        tariff = {"resource": "electricity", "tariff_start": "2026-08-01", "tariff_end": "2026-08-03"}
        with closing(ResourceStore()) as store:
            configure(store, office, {**tariff, "serial": "SER-1", "installed_at": "2026-08-01", "rate": "7"})
            meter = store.meters("A")[0].meter
            for day, value in [(1, 100), (3, 120)]:
                store.submit_reading(Reading(meter.id, utc(day), Decimal(value), "kWh"), author="demo", status="confirmed")
            before = calculate_charges(store, office_id="A", start=utc(1), end=utc(3))
            for _ in range(2):
                change_tariff(store, office, {**tariff, "rate": "9"})
            after = calculate_charges(store, office_id="A", start=utc(1), end=utc(3))
            self.assertEqual(after["resources"][0]["variable_charge_rub"], "180.00")
            self.assertEqual([row["version"] for row in store.tariff_versions()], [1, 2])
            self.assertEqual(store.get_calculation(before["id"])["resources"][0]["variable_charge_rub"], "140.00")

    def test_partial_or_atomic_import_and_repeat_after_reopen(self):
        database = Database().temporary()
        self.addCleanup(database.drop)
        with closing(ResourceStore(database)) as store:
            meter = Meter("m", "A", "electricity", "kWh", utc(1))
            store.register_meter(RegisteredMeter(meter, "SER-1"))
            content = ("meter_id,measured_at,value,unit\n"
                       "m,2026-08-01T00:00:00Z,100,kWh\n"
                       "m,2026-08-02T00:00:00Z,150,m3\n")
            batch, preview = store.stage_import(content, office_id="A", actor="demo", origin="csv")
            self.assertEqual(preview["candidates"], 1)
            blocked = store.confirm_import(batch, actor="demo")
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(store.readings("m"), [])
            result = store.confirm_import(batch, actor="demo", atomic=False)
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["applied"], 1)
        with closing(ResourceStore(database)) as store:
            self.assertEqual(store.confirm_import(batch, actor="demo"), result)
            self.assertEqual(len(store.readings("m", confirmed_only=True)), 1)

    def test_replace_correct_and_recalculate_preserves_revisions(self):
        with closing(ResourceStore()) as store:
            old = Meter("old", "A", "electricity", "kWh", utc(1))
            new = Meter("new", "A", "electricity", "kWh", utc(2))
            store.register_meter(RegisteredMeter(old, "SER-1"))
            store.replace_meter(old.id, RegisteredMeter(new, "SER-2"))
            for meter, day, amount in [(old, 1, 100), (old, 2, 140), (new, 2, 0), (new, 3, 60)]:
                last = store.submit_reading(
                    Reading(meter.id, utc(day), Decimal(amount), meter.unit),
                    author="demo", status="confirmed",
                )
            rate = TariffVersion("base", 1, utc(1), utc(3), Decimal(7), "electricity", "kWh")
            self.assertEqual(register_tariff(store, rate), 1)
            before = calculate_charges(store, office_id="A", start=utc(1), end=utc(3))
            self.assertEqual(before["resources"][0]["variable_charge_rub"], "700.00")
            correction = Reading(new.id, utc(3), Decimal(70), new.unit)
            current = store.submit_reading(correction, author="demo", replaces_id=last)
            store.transition_reading(current, "confirmed", "reviewer")
            self.assertEqual(store.readings(new.id)[1]["status"], "superseded")
            self.assertEqual(store.reading_history(last)[-1]["status"], "superseded")
            self.assertEqual(register_tariff(
                store, TariffVersion("base", 1, utc(1), utc(3), Decimal(9), "electricity", "kWh"),
            ), 2)
            after = calculate_charges(store, office_id="A", start=utc(1), end=utc(3))
            self.assertEqual(after["resources"][0]["variable_charge_rub"], "990.00")
            self.assertEqual(store.get_calculation(before["id"]), before)

    def test_report_handles_overlap_of_civil_clock_hours(self):
        zone = ZoneInfo("Europe/Berlin")
        start = datetime(2026, 10, 25, 2, 30, tzinfo=zone, fold=0)
        end = datetime(2026, 10, 25, 2, 30, tzinfo=zone, fold=1)
        with closing(ResourceStore()) as store:
            meter = Meter("m", "A", "electricity", "kWh", start)
            store.register_meter(RegisteredMeter(meter, "SER-1"))
            for instant, amount in [(start, 100), (end, 110)]:
                store.submit_reading(Reading("m", instant, Decimal(amount), "kWh"),
                                     author="demo", status="confirmed")
            register_tariff(store, TariffVersion(
                "base", 1, start, end, Decimal(2), "electricity", "kWh",
            ))
            result = calculate_charges(store, office_id="A", start=start, end=end)
            self.assertEqual(result["resources"][0]["variable_charge_rub"], "20.00")
