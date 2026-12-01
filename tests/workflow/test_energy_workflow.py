import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from backend.analytics.archive import DemoArchive
from demo.workflow_hourly import run_hourly
from demo.workflow_monthly import run_monthly


ARCHIVE = Path(__file__).resolve().parents[2] / "dataset/pei-demo-2026q3-v1.zip"


class EnergyWorkflowTest(unittest.TestCase):
    def test_same_office_monthly_and_hourly_paths(self):
        with DemoArchive(ARCHIVE) as archive:
            office, = archive.select_offices(office_id="DEMO-OPS-0012")
            monthly = run_monthly(
                archive, office, resource="electricity",
                start=date(2026, 8, 1), end=date(2026, 9, 1),
                reference_start=date(2025, 8, 1), reference_end=date(2025, 9, 1),
            )
            hourly = run_hourly(archive, office, start=date(2026, 7, 6), end=date(2026, 7, 23))

        self.assertEqual(monthly["comparison"]["quantity"]["absolute"], Decimal("5.898664"))
        self.assertEqual(monthly["comparison"]["variable_charge_rub"]["absolute"], Decimal("329.28"))
        self.assertEqual(monthly["import"]["repeat_added_rows"], 0)
        self.assertEqual(monthly["diagnosis"]["status"], "unavailable")
        self.assertEqual(hourly["import"]["repeat_added_rows"], 0)
        self.assertEqual(hourly["analytics_input"]["stored_period_intervals"], 408)
        readings = hourly["hourly_readings"]
        self.assertEqual(len(readings), 408)
        self.assertEqual(readings[0]["day"], date(2026, 7, 6))
        self.assertEqual(readings[-1]["day"], date(2026, 7, 22))
        self.assertEqual(sum(row["quantity"] for row in readings), Decimal("452.668320"))
        self.assertEqual(hourly["accounting"]["quantity"], "452.668320")
        self.assertEqual(hourly["analytics_input"]["period_quantity_subtotal"], Decimal("452.668320"))
        self.assertEqual(hourly["accounting"]["variable_charge_rub"], "4354.67")
        card, = hourly["recommendations"]
        self.assertEqual(card["observation"]["residual_cost_rub"], Decimal("1350.05740896"))
        self.assertIsNone(card["effect"]["confirmed_savings"])

    def test_compare_quarter_and_calendar_year(self):
        with DemoArchive(ARCHIVE) as archive:
            office, = archive.select_offices(office_id="DEMO-OPS-0012")
            quarter = run_monthly(
                archive, office, resource="electricity",
                start=date(2026, 7, 1), end=date(2026, 10, 1),
                reference_start=date(2025, 7, 1), reference_end=date(2025, 10, 1),
            )
            year = run_monthly(
                archive, office, resource="electricity",
                start=date(2025, 1, 1), end=date(2026, 1, 1),
                reference_start=date(2024, 1, 1), reference_end=date(2025, 1, 1),
                normalize_daily=True,
            )

        self.assertEqual(quarter["status"], "available")
        self.assertEqual(quarter["current"]["quantity"], Decimal("2125.354368"))
        self.assertEqual(quarter["reference"]["quantity"], Decimal("1818.481512"))
        self.assertEqual(quarter["comparison"]["cost_unit"], "RUB")
        self.assertTrue(quarter["comparison"]["tax_basis_matches"])
        self.assertEqual(quarter["comparison"]["variable_charge_rub"]["absolute"],
                         quarter["current"]["variable_charge_rub"] - quarter["reference"]["variable_charge_rub"])
        self.assertEqual(year["status"], "available")
        self.assertEqual(year["comparison"]["quantity_unit"], "kWh/day")
        self.assertEqual(year["comparison"]["cost_unit"], "RUB/day")
        self.assertEqual(year["comparison"]["quantity"]["current"], year["current"]["quantity"] / 365)
        self.assertEqual(year["comparison"]["quantity"]["reference"], year["reference"]["quantity"] / 366)
        self.assertEqual(year["comparison"]["variable_charge_rub"]["absolute"],
                         year["current"]["variable_charge_rub"] / 365 - year["reference"]["variable_charge_rub"] / 366)

    def test_missing_hourly_data_yields_measurement_request(self):
        with DemoArchive(ARCHIVE) as archive:
            office, = archive.select_offices(office_id="DEMO-OPS-0012")
            result = run_hourly(archive, office, start=date(2026, 6, 15), end=date(2026, 6, 21))
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["import"]["applied_rows"], 0)
        self.assertEqual(result["hourly_readings"], [])
        self.assertIsNone(result["accounting"]["variable_charge_rub"])
        card, = result["recommendations"]
        self.assertEqual(card["status"], "needs_measurement")
        self.assertIsNone(card["effect"]["scenario"])
