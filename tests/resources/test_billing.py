import unittest
from datetime import datetime, timezone
from decimal import Decimal

from backend.resources.accounting import Interval, Meter
from backend.resources.billing import IntervalReading, TariffVersion, interval_consumption, tariff_charges


def day(value):
    return datetime(2026, 8, value, tzinfo=timezone.utc)


def observation(start, end, value):
    return IntervalReading("meter", day(start), day(end), Decimal(value), "kWh")


def tariff(key, version, start, end, price, **scope):
    return TariffVersion(
        key, version, day(start), day(end), Decimal(price), "electricity", "kWh", **scope
    )


class BillingTest(unittest.TestCase):
    def test_exact_intervals_gap_and_overlap(self):
        meter = Meter("meter", "office", "electricity", "kWh", day(1), multiplier=Decimal(2))
        first = observation(1, 2, 20)
        second = observation(3, 4, 30)
        intervals, issues = interval_consumption(meter, [second, first, first], start=day(1), end=day(4))
        self.assertEqual(intervals, [
            Interval(day(1), day(2), Decimal(40)),
            Interval(day(3), day(4), Decimal(60)),
        ])
        self.assertEqual(issues, [
            "meter: missing readings for [2026-08-02T00:00:00+00:00, 2026-08-03T00:00:00+00:00)",
        ])
        with self.assertRaisesRegex(ValueError, "overlapping interval readings"):
            interval_consumption(meter, [first, observation(1, 3, 40)])

    def test_version_and_office_override_preserve_volume(self):
        versions = [
            tariff("region", 1, 1, 6, 6, region_id="region"),
            tariff("region", 2, 1, 6, 7, region_id="region", source="agreement"),
            tariff("office", 1, 3, 6, 9, office_id="office", vat_included=True),
        ]
        interval = Interval(day(1), day(6), Decimal(100))
        charges = tariff_charges(
            interval, versions, resource="electricity", unit="kWh",
            office_id="office", region_id="region",
        )
        self.assertEqual([item.interval.quantity for item in charges], [40, 60])
        self.assertTrue(all(item.interval.estimated for item in charges))
        self.assertEqual([item.amount for item in charges], [280, 540])
        self.assertEqual([item.tariff for item in charges], versions[1:])
        pinned = tariff_charges(
            interval, versions[:1], resource="electricity", unit="kWh", region_id="region"
        )
        self.assertEqual(pinned[0].amount, 600)
        self.assertFalse(pinned[0].interval.estimated)

    def test_zoned_plan_requires_band(self):
        tariffs = [
            tariff("base", 1, 1, 6, 7),
            tariff("day", 1, 1, 6, 9, category="business", band="day"),
            tariff("night", 1, 1, 6, 4, category="business", band="night"),
        ]
        interval = Interval(day(1), day(3), Decimal(40))
        context = dict(resource="electricity", unit="kWh", category="business")
        with_band = tariff_charges(interval, tariffs, band="night", **context)
        self.assertEqual(with_band[0].amount, 160)
        missing_band = tariff_charges(interval, tariffs, **context)
        self.assertIsNone(missing_band[0].amount)
        self.assertEqual(missing_band[0].interval.quantity, 40)
        with self.assertRaisesRegex(ValueError, "overlapping tariffs"):
            tariff_charges(
                interval, tariffs + [tariff("another", 1, 1, 6, 8)],
                band="night", **context,
            )
