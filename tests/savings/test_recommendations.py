import unittest
from dataclasses import FrozenInstanceError
from datetime import date
from decimal import Decimal

from backend.analytics.night import NightEpisode
from backend.savings.recommendations import recommend_daily, recommend_night


START = date(2026, 8, 3)
STOP = date(2026, 8, 13)
PERIOD_END = date(2026, 8, 16)


class RecommendationsTest(unittest.TestCase):
    def test_daily_residual_becomes_diagnostic_card_without_claiming_savings(self):
        analysis = {
            "office_id": "DEMO-OPS-0015", "resource": "water", "unit": "m3",
            "model_version": "daily-ridge-1", "status": "available",
            "period": {"start": START, "end": PERIOD_END},
            "validation": {"mae": Decimal("0.01")},
            "days": [{"day": START, "quality": "modeled", "observed": Decimal("1.24"),
                      "expected": Decimal("0.99"), "baseline_method": "activity_adjusted"}],
            "episodes": [{"start": START, "end": STOP, "id": "water-episode", "active": False,
                          "observed": Decimal("10.5"), "expected": Decimal("8"), "excess": Decimal("2.5"),
                          "estimated_cost_rub": Decimal("158.525"), "tariff_ids": ["water-tariff"]}],
        }
        card, = recommend_daily(analysis, dataset_id="demo/1")
        self.assertEqual(card["episode_status"], "historical")
        self.assertEqual(card["observation"]["quality"], ("modeled",))
        self.assertEqual(card["observation"]["residual_cost_rub"], Decimal("158.525"))
        self.assertEqual(card["effect"]["scenario"]["quantity"]["max"], Decimal("2.5"))
        self.assertIsNone(card["effect"]["expected_savings"])
        self.assertIsNone(card["effect"]["confirmed_savings"])
        self.assertIsNone(card["economics"]["payback_months"])
        self.assertIsNone(card["asset_id"])
        self.assertEqual(card["evidence"][0].dataset_id, "demo/1")
        with self.assertRaises(FrozenInstanceError):
            card["evidence"][0].dataset_id = "another"
        self.assertIn("частые показания", " ".join(card["action"]["checks"]))

    def test_missing_interval_data_gives_measurement_plan_and_no_financial_estimate(self):
        report = {
            "office_id": "DEMO-OPS-0012", "resource": "electricity", "unit": "kWh",
            "status": "unavailable", "reason": "hourly_observations_required",
            "start": START, "end_exclusive": PERIOD_END,
            "coverage": {"days_expected": 13, "days_comparable": 0},
        }
        card, = recommend_night(report)
        self.assertEqual(card["status"], "needs_measurement")
        self.assertEqual(card["observation"]["problem_days"], 13)
        self.assertIsNone(card["effect"]["scenario"])
        self.assertEqual(card["missing_data"][0]["code"], "comparable_observations")

    def test_interval_cost_remains_unknown_when_rates_are_incomplete(self):
        episode = NightEpisode(
            "DEMO-OPS-0012", START, STOP, "active", 10,
            Decimal("155.0"), Decimal("30"), Decimal("125"), None,
            ("partially-covered-tariff",), ("modeled",),
        )
        result = {
            "office_id": "DEMO-OPS-0012", "resource": "electricity", "unit": "kWh",
            "episodes": (episode,), "status": "ok",
        }
        card, = recommend_night(result)
        self.assertIsNone(card["observation"]["residual_cost_rub"])
        self.assertIsNone(card["effect"]["scenario"]["variable_cost_rub"])
        self.assertEqual(card["episode_status"], "active_at_window_end")
        self.assertTrue(any(row["code"] == "variable_tariff" for row in card["missing_data"]))
        self.assertIn("критич", " ".join(card["limitations"]))


if __name__ == "__main__":
    unittest.main()
