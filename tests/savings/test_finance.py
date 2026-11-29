import unittest
from datetime import date
from decimal import Decimal

from backend.savings.finance import PairedDay, annual_scenario, paired_savings


def _day(day, baseline, post, rate, *, prior=None, tax="gross", prior_tax=None, unit="kWh"):
    return PairedDay(
        day=date(2026, 8, day), resource="electricity", unit=unit,
        baseline_quantity=Decimal(baseline) if baseline is not None else None,
        post_quantity=Decimal(post) if post is not None else None,
        current_rate=Decimal(rate) if rate is not None else None,
        prior_rate=Decimal(prior) if prior is not None else None,
        current_tax_basis=tax, prior_tax_basis=prior_tax,
    )


def _pair(*rows):
    return paired_savings(
        rows, start=date(2026, 8, 1), end=date(2026, 8, 3),
        resource="electricity", unit="kWh",
    )


class FinanceTest(unittest.TestCase):
    def test_annual_reference_and_missing_costs(self):
        inputs = dict(area=200, annual_intensity=180, rate=8, reduction=Decimal("0.2"), capex=60000)
        result = annual_scenario(**inputs, annual_opex_delta=0)
        self.assertEqual(result["baseline_annual_quantity"], Decimal("36000"))
        self.assertEqual(result["gross_annual_savings_rub"], Decimal("57600"))
        self.assertEqual(result["post_annual_variable_cost_rub"], Decimal("230400"))
        self.assertEqual(result["payback_months"], Decimal("12.5"))
        missing = annual_scenario(**inputs)
        self.assertEqual(missing["gross_annual_savings_rub"], Decimal("57600"))
        self.assertIsNone(missing["payback_months"])
        self.assertEqual(missing["missing_data"], ["annual_opex_delta"])
        self.assertIsNone(annual_scenario(**inputs, annual_opex_delta=60_000)["payback_months"])
        self.assertIsNone(annual_scenario(**(inputs | {"reduction": 0}), annual_opex_delta=0)["payback_months"])

    def test_signed_physical_effect_separate_from_tariff_and_bill_change(self):
        result = _pair(
            _day(1, 100, 80, "9", prior="7", prior_tax="gross"),
            _day(2, 10, 40, "8", prior="8", prior_tax="gross"),
        )
        self.assertEqual(result["quantity_savings"], Decimal("-10"))
        self.assertEqual(result["daily"][1]["variable_savings_rub"], Decimal("-240"))
        self.assertEqual(result["variable_savings_rub"], Decimal("-60"))
        self.assertEqual(result["tariff_effect_rub"], Decimal("200"))
        self.assertEqual(result["bill_change_rub"], Decimal("260"))

    def test_coverage_protects_totals_and_preserves_subtotals(self):
        missing = _pair(_day(1, 10, 8, "1.254"), _day(3, 100, 10, "1.254"))
        self.assertEqual(missing["coverage"]["expected_days"], 2)
        self.assertEqual(missing["coverage"]["paired_days"], 1)
        self.assertIsNone(missing["quantity_savings"])
        self.assertIsNone(missing["variable_savings_rub"])
        self.assertEqual(missing["subtotals"]["quantity_savings"], Decimal("2"))
        self.assertEqual(missing["subtotals"]["variable_savings_rub"], Decimal("2.508"))
        self.assertEqual(missing["missing_data"]["missing_paired_day"], [date(2026, 8, 2)])

        missing_tariff = _pair(_day(1, 10, 8, "1"), _day(2, 10, 5, None))
        self.assertEqual(missing_tariff["quantity_savings"], Decimal("7"))
        self.assertIsNone(missing_tariff["variable_savings_rub"])
        self.assertEqual(missing_tariff["coverage"]["priced_days"], 1)

    def test_incompatible_current_and_historical_tax_bases(self):
        result = _pair(
            _day(1, 10, 8, "9", prior="7", prior_tax="gross"),
            _day(2, 10, 5, "8", prior="7", tax="net", prior_tax="gross"),
        )
        self.assertEqual(result["quantity_savings"], Decimal("7"))
        self.assertIsNone(result["variable_savings_rub"])
        self.assertIsNone(result["bill_change_rub"])
        self.assertEqual(result["subtotals"]["by_tax_basis"]["net"]["variable_savings_rub"]["subtotal"], Decimal("40"))
        self.assertEqual(result["coverage"]["comparable_tariff_days"], 1)

    def test_rejects_nonfinite_numbers_duplicate_days_and_incompatible_units(self):
        with self.assertRaisesRegex(ValueError, "finite"):
            _pair(_day(1, "NaN", 8, "7"))
        with self.assertRaisesRegex(ValueError, "at most 1"):
            annual_scenario(area=200, annual_intensity=180, rate=8, reduction=Decimal("1.01"))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            _pair(_day(1, 10, 8, "7"), _day(1, 10, 8, "7"))
        with self.assertRaisesRegex(ValueError, "resource and unit"):
            _pair(_day(1, 10, 8, "7", unit="m³"))
