import io
import unittest
from datetime import datetime, timezone
from decimal import Decimal as D

from backend.resources.accounting import Interval, Meter, Reading, Tariff, consumption, variable_charges
from backend.resources.imports import preview_csv


def day(value):
    return datetime(2026, 8, value, tzinfo=timezone.utc)


def reading(instant, value, rollover=False):
    return Reading("meter", day(instant), D(value), "kWh", rollover)


class AccountingTest(unittest.TestCase):
    def test_confirmed_rollover_and_multiplier(self):
        meter = Meter("meter", "office", "electricity", "kWh", day(1),
                      multiplier=D(2), rollover_modulus=D(1000))
        intervals, issues = consumption(meter, [reading(1, 990), reading(2, 10, True)])
        self.assertEqual(intervals, [Interval(day(1), day(2), D(40))])
        self.assertEqual(issues, [])

    def test_bad_reading_does_not_inflate_following_delta(self):
        meter = Meter("meter", "office", "electricity", "kWh", day(1))
        intervals, issues = consumption(
            meter, [reading(1, 100), reading(2, 5), reading(3, 101), reading(4, 103)]
        )
        self.assertEqual(intervals, [Interval(day(3), day(4), D(2))])
        self.assertIn("negative delta", issues[0])

    def test_tariff_change_with_exact_intervals_or_estimated_split(self):
        tariffs = [Tariff("a", day(1), day(3), D(7)), Tariff("b", day(3), day(6), D(9))]
        measured = [Interval(day(1), day(3), D(40)), Interval(day(3), day(6), D(60))]
        exact = [charge for interval in measured for charge in variable_charges(interval, tariffs)]
        estimated = variable_charges(Interval(day(1), day(6), D(100)), tariffs)
        for charges, expected_estimate in [(exact, False), (estimated, True)]:
            self.assertEqual(sum(charge.amount for charge in charges), D(820))
            self.assertEqual([charge.interval.estimated for charge in charges], [expected_estimate] * 2)
        self.assertIsNone(variable_charges(measured[1], tariffs[:1])[0].amount)

    def test_csv_preview_is_repeatable_and_rejects_bad_rows(self):
        meter = Meter("meter", "office", "electricity", "kWh", day(1))
        source = """meter_id,measured_at,value,unit
meter,2026-08-01T03:00:00+03:00,100,kWh
meter,2026-08-02T00:00:00Z,,kWh
meter,2026-08-03T00:00:00Z,10,kWh
meter,2026-08-04T00:00:00Z,105,m3
meter,2026-08-05T00:00:00Z,110,kWh
"""
        existing = [reading(1, 100)]
        accepted, issues = preview_csv(io.StringIO(source), {"meter": meter}, existing)
        self.assertEqual(accepted, [reading(5, 110)])
        self.assertEqual([issue.line for issue in issues], [2, 3, 4, 5])
        repeated, _ = preview_csv(io.StringIO(source), {"meter": meter}, existing + accepted)
        self.assertEqual(repeated, [])
