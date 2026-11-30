from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.database import Database
from demo.operations import OperationsStore
from demo.savings_verification import SavingsVerification, _assessment_period, _month_result, _rate, _synthetic_result
from backend.analytics.model import Observation


class SavingsVerificationTests(unittest.TestCase):
    def test_import_prices_signed_volume_effect_separately_from_tariff(self):
        saved = {
            "office_id": "OPS-1", "mode": "monthly", "token": "batch", "saved_at": "2026-09-01",
            "receipt": {"applied": 4},
            "report": {
                "resource": "electricity", "unit": "kWh",
                "source": {
                    "data_origin": "uploaded_unverified", "readings": "uploaded_cumulative_registers",
                    "tariffs": "synthetic_variable_tariffs",
                },
                "reference": {
                    "start": "2025-08-01", "end_exclusive": "2025-09-01", "quantity": "20",
                    "tariff_ids": ["prior"], "calculation_id": "baseline",
                },
                "current": {
                    "start": "2026-08-01", "end_exclusive": "2026-09-01", "quantity": "24",
                    "tariff_ids": ["current"], "calculation_id": "post",
                },
            },
        }
        archive = SimpleNamespace(rates={
            "prior": {"vat_mode": "gross_assumed", "unit_rate": "2"},
            "current": {"vat_mode": "gross_assumed", "unit_rate": "3"},
        })
        imports = SimpleNamespace(get=lambda _: saved)
        payload = {"import_token": "batch", "comparability_note": "Сопоставимые условия."}
        result = _month_result(archive, imports, {"id": "OPS-1"}, "electricity", date(2026, 7, 31), payload)
        self.assertEqual(result["quantity_savings"], Decimal("-4"))
        self.assertEqual(result["variable_savings_rub"], Decimal("-12"))
        self.assertEqual(result["tariff_effect_rub"], Decimal("20"))
        self.assertEqual(result["bill_change_rub"], Decimal("32"))
        with self.assertRaises(LookupError):
            _month_result(archive, imports, {"id": "OPS-2"}, "electricity", date(2026, 7, 31), payload)
        with self.assertRaises(ValueError):
            _month_result(archive, imports, {"id": "OPS-1"}, "electricity", date(2026, 8, 1), payload)
        saved["report"]["reference"].update(start="2025-08-02", end_exclusive="2025-09-02")
        saved["report"]["current"].update(start="2026-08-02", end_exclusive="2026-09-02")
        with self.assertRaises(ValueError):
            _month_result(archive, imports, {"id": "OPS-1"}, "electricity", date(2026, 7, 31), payload)

    def test_zero_rate_is_valid_but_nonfinite_and_negative_rates_are_not(self):
        archive = SimpleNamespace(rates={"zero": {"vat_mode": "gross", "unit_rate": 0},
                                         "bad": {"vat_mode": "gross", "unit_rate": "NaN"},
                                         "negative": {"vat_mode": "gross", "unit_rate": "-1"}})
        self.assertEqual(_rate(archive, "zero"), (Decimal(0), "gross"))
        self.assertEqual(_rate(archive, "bad"), (None, None))
        self.assertEqual(_rate(archive, "negative"), (None, None))

    def test_synthetic_base_ignores_days_between_intervention_and_post_period(self):
        start = date(2026, 5, 1)
        intervention = date(2026, 6, 15)
        month = date(2026, 6, 20)
        end = date(2026, 6, 23)
        rates = {"t": {"vat_mode": "gross", "unit_rate": "3"}}

        def daily(resource, offices, left, right):
            for daynum in range(left.toordinal(), right.toordinal()):
                day = date.fromordinal(daynum)
                quantity = Decimal(10 if day < intervention else 50 if day < month else 8)
                yield Observation(
                    "OPS-1", day, resource, "kWh", quantity, quantity * 3, "modeled", "t",
                    Decimal(8), Decimal(10), Decimal(1), Decimal(0), Decimal(3),
                )

        archive = SimpleNamespace(
            resources={"electricity": "kWh"}, rates=rates, start=start, end=end,
            offices={"OPS-1": object()}, daily=daily, evidence=lambda: {"dataset_id": "test"},
        )
        result = _synthetic_result(archive, {"id": "OPS-1"}, "electricity", intervention, month, end)
        self.assertEqual(result["baseline_quantity"], Decimal("30"))
        self.assertEqual(result["quantity_savings"], Decimal("6"))
        self.assertEqual(result["variable_savings_rub"], Decimal("18"))
        self.assertLessEqual(result["baseline"]["validation"]["end"], intervention)

    def test_only_verified_work_and_local_completion_time_are_valid(self):
        event = {"status": "completed", "recorded_at": "2026-07-31T22:00:00+00:00"}
        office = {"timezone": "Europe/Moscow"}
        payload = {"intervention_date": "2026-08-01"}
        self.assertEqual(
            _assessment_period({"status": "verified"}, [event], office, payload),
            (date(2026, 8, 1), date(2026, 8, 1)),
        )
        for invalid in (
            ({"status": "completed"}, payload),
            ({"status": "verified"}, {"intervention_date": "2026-08-02"}),
        ):
            with self.assertRaises(ValueError):
                _assessment_period(invalid[0], [event], office, invalid[1])


    def test_verified_assessment_persists_and_prevents_duplicate_attribution(self):
        db = Database().temporary()
        self.addCleanup(db.drop)
        operations = OperationsStore(db, clock=lambda: datetime(2026, 9, 3, tzinfo=timezone.utc))
        self.addCleanup(operations.close)
        store = SavingsVerification(db)
        self.addCleanup(store.close)

        def verified_work():
            row = operations.create_work({
                "office_id": "OPS-1", "work_type": "repair", "title": "Проверка",
                "planned_at": "2026-07-30T06:00:00+00:00", "due_at": "2026-07-30T08:00:00+00:00",
            }, "test")
            for status in ("assigned", "accepted", "in_progress", "completed", "verified"):
                row = operations.transition(row["id"], status, row["version"], "test",
                                            assignee="test" if status == "assigned" else None)
            return row

        work = verified_work()
        other = verified_work()
        office = {"id": "OPS-1", "timezone": "Europe/Moscow"}
        payload = {"intervention_date": "2026-07-31", "source": "approved_import", "resource": "electricity"}
        archive = SimpleNamespace(resources={"electricity": "kWh"})
        result = {"start": date(2026, 8, 1), "end": date(2026, 9, 1),
                  "source": "approved_import", "quantity_savings": Decimal("-4")}
        with patch("demo.savings_verification._month_result", return_value=result):
            saved = store.save(work, operations.history(work["id"]), office, payload,
                               archive=archive, import_history=None, actor="test")
            self.assertEqual(saved, store.get(work["id"]))
            self.assertEqual(saved, store.save(work, operations.history(work["id"]), office, payload,
                                               archive=archive, import_history=None, actor="another"))
            with self.assertRaisesRegex(ValueError, "уже учтены"):
                store.save(other, operations.history(other["id"]), office, payload,
                           archive=archive, import_history=None, actor="test")
