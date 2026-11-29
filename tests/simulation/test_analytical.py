"""Unit tests for the analytical Simulation Engine core (T14, analytical T15, 11 §4)."""

from __future__ import annotations

import copy
import math
import unittest

from backend.simulation.analytical import MODEL_VERSION, analyze
from backend.simulation.queueing import (
    erlang_c,
    estimate_rates_from_history,
    mg1_pollaczek_khinchine,
    mm1_metrics,
    mmc_metrics,
    wait_exceedance_probability,
    wait_quantile,
)
from backend.simulation.reliability import (
    aggregate_office_risks,
    conditional_failure_probability,
    weibull_cdf,
    weibull_hazard,
    weibull_reliability,
)


def _control_inputs(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "planned": 10,
        "other": 0,
        "assets": [],
        "horizon_years": 1,
        "working_days": 250,
        "mu": 4,
        "crews": 4,
        "candidates": [3, 4, 5, 6],
        "crew_cost": 8000,
        "waiting_loss": 15000,
        "wait_limit_days": 1,
        "quantile": 0.95,
        "budget": None,
        "max_wait_breach": None,
    }
    base.update(overrides)
    return base


class TestQueueingT14(unittest.TestCase):
    """T14: stationary M/M/1, M/M/c, boundaries, stability, and published benchmarks."""

    def test_mm1_benchmark_and_mmc_c1_equivalence(self) -> None:
        res_mm1 = mm1_metrics(arrival_rate=6, service_rate=8, wait_limit_days=0.5, quantile=0.9)
        res_mmc = mmc_metrics(
            arrival_rate=6, service_rate=8, crews=1, wait_limit_days=0.5, quantile=0.9
        )

        self.assertTrue(res_mm1["stable"])
        self.assertAlmostEqual(res_mm1["rho"], 0.75, places=12)
        self.assertAlmostEqual(res_mm1["mean_system"], 0.5, places=12)
        self.assertAlmostEqual(res_mm1["mean_wait"], 0.375, places=12)
        self.assertAlmostEqual(res_mm1["lq"], 2.25, places=12)
        self.assertAlmostEqual(res_mm1["l"], 3.0, places=12)

        for key in res_mm1:
            if isinstance(res_mm1[key], float):
                self.assertAlmostEqual(res_mm1[key], res_mmc[key], places=12)
            else:
                self.assertEqual(res_mm1[key], res_mmc[key])

    def test_mmc_benchmarks_and_monotonicity(self) -> None:
        c3 = mmc_metrics(arrival_rate=10, service_rate=4, crews=3, wait_limit_days=1, quantile=0.95)
        self.assertTrue(c3["stable"])
        self.assertAlmostEqual(c3["rho"], 10 / 12, places=12)
        self.assertAlmostEqual(c3["p_wait"], 0.7022471910, places=9)
        self.assertAlmostEqual(c3["mean_wait"], 0.3511235955, places=9)
        self.assertAlmostEqual(c3["lq"], 3.5112359551, places=9)
        self.assertAlmostEqual(c3["mean_wait"] * 8, 2.809, places=3)

        c4 = mmc_metrics(arrival_rate=10, service_rate=4, crews=4, wait_limit_days=1, quantile=0.95)
        self.assertTrue(c4["stable"])
        self.assertAlmostEqual(c4["p_wait"], 0.3198567042, places=8)
        self.assertAlmostEqual(c4["mean_wait"], 0.0533094507, places=8)
        self.assertAlmostEqual(c4["mean_wait"] * 8, 0.4265, places=4)

        waits = [mmc_metrics(10, 4, c)["mean_wait"] for c in range(3, 12)]
        for prev, curr in zip(waits, waits[1:]):
            self.assertGreater(prev, curr)

    def test_boundaries_zero_arrival_and_overload(self) -> None:
        idle = mmc_metrics(arrival_rate=0, service_rate=4, crews=3, wait_limit_days=0, quantile=0.95)
        self.assertTrue(idle["stable"])
        self.assertEqual(idle["rho"], 0.0)
        self.assertEqual(idle["p_wait"], 0.0)
        self.assertEqual(idle["mean_wait"], 0.0)
        self.assertAlmostEqual(idle["mean_system"], 0.25, places=12)
        self.assertEqual(idle["lq"], 0.0)
        self.assertEqual(idle["l"], 0.0)
        self.assertEqual(idle["wait_breach"], 0.0)
        self.assertEqual(idle["wait_quantile"], 0.0)

        for lam, mu, c, expected_rho in [
            (12.0, 4.0, 3, 1.0),
            (15.0, 4.0, 3, 1.25),
            (0.3, 0.1, 3, 1.0),
        ]:
            ov = mmc_metrics(lam, mu, c)
            self.assertFalse(ov["stable"])
            self.assertAlmostEqual(ov["rho"], expected_rho, places=12)
            for key in ("p_wait", "mean_wait", "mean_system", "lq", "l", "wait_breach", "wait_quantile"):
                self.assertIsNone(ov[key])

    def test_large_c_erlang_c_numerical_stability(self) -> None:
        # c=250 overflows naive factorial (171! > float max)
        p_wait = erlang_c(arrival_rate=240.0, service_rate=1.0, crews=250)
        self.assertTrue(math.isfinite(p_wait))
        self.assertGreater(p_wait, 0.0)
        self.assertLess(p_wait, 1.0)

    def test_wait_quantile_point_mass_and_exceedance_inverse(self) -> None:
        c4 = mmc_metrics(10, 4, 4, wait_limit_days=0.0, quantile=0.5)
        # 1 - P_wait ≈ 0.6801 > 0.5 => median wait is exactly 0
        self.assertEqual(c4["wait_quantile"], 0.0)
        self.assertAlmostEqual(c4["wait_breach"], c4["p_wait"], places=12)

        q95 = wait_quantile(c4["p_wait"], 10, 4, 4, 0.95)
        self.assertGreater(q95, 0.0)
        tail = wait_exceedance_probability(c4["p_wait"], 10, 4, 4, q95)
        self.assertAlmostEqual(tail, 0.05, places=12)

    def test_history_rate_estimation_and_mg1_helper(self) -> None:
        est = estimate_rates_from_history(
            arrivals_count=50, observation_period=10.0, service_durations=[0.2, 0.3, 0.25]
        )
        self.assertAlmostEqual(est["arrival_rate"], 5.0, places=12)
        self.assertAlmostEqual(est["service_rate"], 4.0, places=12)
        self.assertTrue(est["is_small_sample"])

        # Exponential service S ~ Exp(8): E[S]=1/8, E[S^2]=2/64=1/32 matches M/M/1(6,8)
        mg1 = mg1_pollaczek_khinchine(6.0, 1.0 / 8.0, 2.0 / 64.0)
        self.assertAlmostEqual(mg1["mean_wait"], 0.375, places=12)


class TestReliabilityT15(unittest.TestCase):
    """Analytical T15: Weibull functions, memoryless benchmark, and edge stability."""

    def test_exponential_benchmark_memoryless_and_zero_horizon(self) -> None:
        expected = -math.expm1(-0.1)  # ≈ 0.095162581964
        self.assertAlmostEqual(expected, 0.09516258, places=8)

        # Include huge age=5000 where R(age) underflows to 0.0 in float64
        for age in (0.0, 1.0, 15.0, 5000.0):
            p = conditional_failure_probability(age_years=age, horizon_years=1.0, beta=1.0, eta_years=10.0)
            self.assertAlmostEqual(p, expected, places=12)

        self.assertEqual(conditional_failure_probability(5.0, 0.0, 2.0, 10.0), 0.0)
        self.assertEqual(weibull_reliability(0.0, 2.0, 10.0), 1.0)
        self.assertEqual(weibull_cdf(0.0, 2.0, 10.0), 0.0)

    def test_infant_mortality_zero_age_and_small_dt_precision(self) -> None:
        self.assertTrue(math.isinf(weibull_hazard(0.0, beta=0.5, eta=10.0)))
        self.assertEqual(weibull_hazard(0.0, beta=1.0, eta=10.0), 0.1)
        self.assertEqual(weibull_hazard(0.0, beta=2.0, eta=10.0), 0.0)

        p_zero_age = conditional_failure_probability(0.0, 1e-4, beta=0.5, eta_years=10.0)
        self.assertTrue(0.0 < p_zero_age < 1.0)
        self.assertAlmostEqual(p_zero_age, -math.expm1(-math.sqrt(1e-5)), places=12)

        # Small dt relative to age: exact delta_H = ((10 + 1e-9)^2 - 10^2) / 100 ≈ 2e-10
        p_small = conditional_failure_probability(10.0, 1e-9, beta=2.0, eta_years=10.0)
        self.assertAlmostEqual(p_small, 2e-10, delta=1e-18)

    def test_office_aggregation(self) -> None:
        risks = [
            {"id": "a1", "office_id": "ops-1", "probability": 0.1},
            {"id": "a2", "office_id": "ops-1", "probability": 0.25},
            {"id": "a3", "office_id": "ops-2", "probability": 0.05},
        ]
        by_office = aggregate_office_risks(risks)
        self.assertAlmostEqual(by_office["ops-1"]["expected_failures"], 0.35, places=12)
        self.assertEqual(by_office["ops-1"]["max_asset_probability"], 0.25)
        self.assertEqual(by_office["ops-2"]["asset_count"], 1)


class TestAnalyticalContract(unittest.TestCase):
    """Contract analyze(inputs): control call, economics, horizons, immutability, errors."""

    def test_contract_control_call_and_immutability(self) -> None:
        inputs = _control_inputs()
        snapshot = copy.deepcopy(inputs)

        result = analyze(inputs)

        self.assertEqual(inputs, snapshot)
        self.assertEqual(result["model_version"], MODEL_VERSION)
        self.assertEqual(result["risks"], [])
        self.assertEqual(result["expected_failures"], 0.0)
        self.assertEqual(result["failure_rate"], 0.0)
        self.assertEqual(result["arrival_rate"], 10.0)
        self.assertAlmostEqual(result["queue"]["mean_wait"], 0.0533094507, places=8)
        self.assertEqual(result["best_crews"], 4)
        self.assertTrue(len(result["assumptions"]) > 0)
        self.assertTrue(len(result["limitations"]) > 0)

        # Cross-check crews=3 from CONTRACT integration acceptance note
        res_c3 = analyze(_control_inputs(crews=3))
        self.assertAlmostEqual(res_c3["queue"]["mean_wait"], 0.3511235955, places=8)

    def test_crew_economics_benchmark_c3_to_c11_and_sensitivity(self) -> None:
        result = analyze(_control_inputs(candidates=list(range(3, 12))))
        by_c = {opt["crews"]: opt for opt in result["options"]}

        self.assertEqual(len(result["options"]), 9)
        self.assertEqual(result["best_crews"], 4)
        self.assertAlmostEqual(by_c[3]["total_cost"], 76668.54, places=2)
        self.assertAlmostEqual(by_c[4]["total_cost"], 39996.42, places=2)
        self.assertAlmostEqual(by_c[5]["total_cost"], 41955.57, places=2)
        self.assertAlmostEqual(by_c[6]["total_cost"], 48508.34, places=2)

        # Changing K/h shifts the economic optimum
        high_loss = analyze(_control_inputs(candidates=list(range(3, 12)), waiting_loss=200000))
        self.assertGreater(high_loss["best_crews"], 4)

    def test_constraints_unstable_candidates_and_tie_break(self) -> None:
        # Include unstable c=2, budget-excluded c=5..6, and SLA-excluded c=3
        res = analyze(
            _control_inputs(
                candidates=[2, 3, 4, 5],
                budget=35000,  # allows c <= 4 (4 * 8000 = 32000)
                max_wait_breach=0.01,  # excludes c=3 (breach ≈ 0.095), allows c=4 (breach ≈ 0.00079)
            )
        )
        by_c = {opt["crews"]: opt for opt in res["options"]}
        self.assertFalse(by_c[2]["queue"]["stable"])
        self.assertEqual(by_c[2]["staffing_cost"], 16000.0)
        self.assertIsNone(by_c[2]["delay_cost"])
        self.assertIsNone(by_c[2]["total_cost"])
        self.assertFalse(by_c[2]["feasible"])
        self.assertFalse(by_c[3]["feasible"])
        self.assertTrue(by_c[4]["feasible"])
        self.assertFalse(by_c[5]["feasible"])
        self.assertEqual(res["best_crews"], 4)

        # Infeasible constraints -> best_crews is None
        infeasible = analyze(_control_inputs(candidates=[3, 4], budget=10000))
        self.assertIsNone(infeasible["best_crews"])

        # Exact cost tie -> smaller crew count wins
        tie = analyze(_control_inputs(planned=0, candidates=[5, 3, 4], crew_cost=0, waiting_loss=0))
        self.assertEqual(tie["best_crews"], 3)

    def test_weibull_to_workday_arrival_and_zero_working_days(self) -> None:
        assets = [
            {"id": "boiler-1", "office_id": "ops-101", "age_years": 5, "beta": 1.0, "eta_years": 10.0},
            {"id": "hvac-2", "office_id": "ops-102", "age_years": 0, "beta": 0.5, "eta_years": 10.0},
        ]
        res = analyze(_control_inputs(planned=2.0, other=1.0, assets=assets, horizon_years=1.0, working_days=250))
        self.assertEqual([r["id"] for r in res["risks"]], ["boiler-1", "hvac-2"])
        self.assertEqual([r["office_id"] for r in res["risks"]], ["ops-101", "ops-102"])
        expected_n = -math.expm1(-0.1) + -math.expm1(-math.sqrt(0.1))
        self.assertAlmostEqual(res["expected_failures"], expected_n, places=12)
        self.assertAlmostEqual(res["failure_rate"], expected_n / 250.0, places=12)
        self.assertAlmostEqual(res["arrival_rate"], 3.0 + expected_n / 250.0, places=12)

        # Positive calendar horizon falling entirely on non-working days
        weekend = analyze(_control_inputs(assets=assets, horizon_years=1.0, working_days=0))
        self.assertAlmostEqual(weekend["expected_failures"], expected_n, places=12)
        self.assertIsNone(weekend["failure_rate"])
        self.assertIsNone(weekend["arrival_rate"])
        self.assertIsNone(weekend["queue"])
        self.assertEqual(weekend["options"], [])
        self.assertIsNone(weekend["best_crews"])

        # Zero calendar horizon => zero probability and zero expected failures
        zero_h = analyze(_control_inputs(assets=assets, horizon_years=0, working_days=0))
        self.assertEqual(zero_h["expected_failures"], 0.0)
        self.assertTrue(all(r["probability"] == 0.0 for r in zero_h["risks"]))
        self.assertIsNone(zero_h["queue"])

    def test_validation_errors_report_field_name(self) -> None:
        bad_cases = [
            ("working_days", _control_inputs(horizon_years=0, working_days=5)),
            ("crews", _control_inputs(crews=True)),
            ("mu", _control_inputs(mu=0)),
            ("planned", _control_inputs(planned=float("nan"))),
            ("quantile", _control_inputs(quantile=1.0)),
            ("max_wait_breach", _control_inputs(max_wait_breach=1.2)),
            ("candidates", _control_inputs(candidates=[3, 3])),
            (
                "assets",
                _control_inputs(
                    assets=[
                        {"id": "x", "office_id": "o1", "age_years": 1, "beta": 1, "eta_years": 5},
                        {"id": "x", "office_id": "o2", "age_years": 2, "beta": 1, "eta_years": 5},
                    ]
                ),
            ),
        ]
        for expected_field, payload in bad_cases:
            with self.assertRaises(ValueError) as ctx:
                analyze(payload)
            self.assertIn(expected_field, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
