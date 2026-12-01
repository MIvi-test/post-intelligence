import unittest
from datetime import date
from decimal import Decimal as D

from backend.analytics.metrics import benchmark, compare_periods, summarize
from backend.analytics.model import Observation, Office


def day(value):
    return date(2026, 8, value)


def office(identifier, area, heating="central"):
    return Office(identifier, "region", "group", "urban", heating, D(area), None, "point", "UTC")


def row(identifier, when, quantity, cost=0, visitors=0, unit="kWh", resource="electricity"):
    return Observation(identifier, day(when), resource, unit, D(quantity), D(cost),
                       "modeled", "tariff", D(8), visitors)


class MetricsTest(unittest.TestCase):
    def test_partial_coverage_matches_intensity_to_its_own_denominator(self):
        offices = [office("A", 100), office("B", 300)]
        rows = [row("A", 1, 100, visitors=40), row("A", 2, 0), row("B", 1, 300, visitors=None)]
        report = summarize(rows, offices, resource="electricity", start=day(1), end=day(3))
        self.assertIsNone(report["quantity"])
        self.assertEqual(report["observed_quantity"], D(400))
        self.assertEqual(report["intensity"]["per_square_meter"], D("1.6"))
        self.assertEqual(report["intensity"]["per_visitor"], D("2.5"))
        self.assertEqual(report["coverage"]["estimated_office_days"], 3)
        self.assertEqual(report["coverage"]["incomplete_office_ids"], ["B"])
        self.assertEqual(report["coverage"]["intensity_matched_office_days"]["per_visitor"], 2)

    def test_zero_denominator_and_incompatible_units_are_explicit(self):
        offices = [office("A", 100)]
        rows = [row("A", 1, 40)]
        report = summarize(rows, offices, resource="electricity", start=day(1), end=day(2))
        self.assertIsNone(report["intensity"]["per_visitor"])
        rows.append(row("A", 2, 40, unit="MWh"))
        with self.assertRaisesRegex(ValueError, "incompatible units"):
            summarize(rows, offices, resource="electricity", start=day(1), end=day(3))

    def test_tariff_change_does_not_change_physical_consumption(self):
        rows = [row("A", 1, 40, 280), row("A", 2, 40, 360)]
        report = compare_periods(rows, [office("A", 100)], resource="electricity", start=day(2),
                                 end=day(3), reference_start=day(1), reference_end=day(2))
        self.assertEqual(report["differences"]["quantity"]["absolute"], D(0))
        self.assertEqual(report["differences"]["variable_cost"]["absolute"], D(80))

    def test_peer_group_uses_textbook_median_and_hides_small_group_rank(self):
        quantities = [840, 910, 870, 1580, 930, 700]
        ids = ["A", "B", "C", "D", "E", "X"]
        offices = [office(identifier, 100, "gas" if identifier == "X" else "central")
                   for identifier in ids]
        rows = [row(identifier, 1, quantity) for identifier, quantity in zip(ids, quantities)]
        arguments = dict(office_id="D", resource="electricity", start=day(1), end=day(2))
        report = benchmark(rows, offices, **arguments)
        self.assertEqual(report["size"], 5)
        self.assertEqual(report["median"], D("9.1"))
        self.assertEqual(report["q1"], D("8.7"))
        self.assertEqual(report["q3"], D("9.3"))
        self.assertEqual(report["percentile"], D(90))
        self.assertAlmostEqual(report["relative_deviation"], D("0.7362637"))
        self.assertEqual(report["excluded"]["X"], "different_or_unknown_heating")
        small = benchmark(rows, offices, minimum_size=6, **arguments)
        self.assertEqual(small["status"], "insufficient_group")
        self.assertIsNone(small["percentile"])
