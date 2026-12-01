from decimal import Decimal
from unittest import TestCase

from backend.savings.portfolio import plan_portfolio


class PortfolioScaleTests(TestCase):
    def test_selects_optimum_from_120_candidates_with_budget_and_overlap(self):
        rows = [
            {"id": str(i), "office_id": "ops", "title": f"Мера {i}",
             "capex_rub": Decimal("10"), "annual_net_savings_rub": Decimal(i + 10),
             "overlap_key": str(i // 2), "mandatory": i == 1}
            for i in range(120)
        ]
        result = plan_portfolio(rows, {"budget_rub": 30, "horizon_months": 12, "mode": "optimize",
                                      "candidate_ids": [row["id"] for row in rows], "required_ids": []})
        self.assertEqual({row["id"] for row in result["selected"]}, {"1", "117", "119"})
        self.assertEqual(result["capex_rub"], Decimal("30"))
        self.assertTrue(result["optimization"]["optimal"])
        self.assertEqual(result["optimization"]["upper_bound_rub"], result["horizon_net_effect_rub"])
        self.assertIsNone(result["checked_combinations"])
