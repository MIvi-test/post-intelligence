import unittest

from backend.simulation.reliability import evaluate_assets_reliability
from demo.infrastructure_map import _forecast, _totals
from demo.asset_risk import risk_unit_and_count


class RiskUnits(unittest.TestCase):
    def test_quantity_and_critical_maximum(self):
        base = dict(id="a", office_id="o", age_years=5, beta=2, eta_years=10)
        group = evaluate_assets_reliability([{**base, "risk_unit": "physical_unit", "quantity": 30}], 1)
        assembly = evaluate_assets_reliability([{**base, "risk_unit": "assembly", "quantity": 30}], 1)
        self.assertAlmostEqual(group["expected_failures"], 30 * assembly["expected_failures"])
        rows = [_forecast(dict(id="a", age_years=5, life_years=10, criticality="low", q_effective=30)),
                _forecast(dict(id="b", age_years=20, life_years=10, criticality="high", q_effective=1))]
        result = _totals(rows).indicators()
        self.assertEqual(result["critical_max_probability"], rows[1]["failure_probability"])
        self.assertGreater(result["critical_max_probability"], result["weighted_risk"])
        self.assertAlmostEqual(result["expected_failures"], 30 * rows[0]["failure_probability"] + rows[1]["failure_probability"])

    def test_unknown_count_and_legacy(self):
        self.assertEqual(risk_unit_and_count({"quantity": "30"}), ("assembly", 1))
        self.assertEqual(risk_unit_and_count({"risk_unit": "physical_unit", "quantity": ""}), ("physical_unit", None))
        row = _forecast(dict(id="a", age_years=5, life_years=10, criticality="high", q_effective=None))
        self.assertIsNone(_totals([row]).indicators()["expected_failures"])
        with self.assertRaises(ValueError):
            evaluate_assets_reliability([dict(id="a", office_id="o", age_years=5, beta=2, eta_years=10, risk_unit="physical_unit")], 1)
