"""Scenario acceptance tests using synthetic inputs."""

from copy import deepcopy
from unittest import TestCase

from backend.simulation.runner import run


def snapshot():
    return {
        "id": "demo",
        "version": "1",
        "period": {"start": "2026-01-01", "end": "2027-01-01", "timezone": "Europe/Moscow"},
        "calendar": {"version": "demo-calendar/1", "hours_per_workday": 8},
        "units": {"money": "RUB", "time": "workday"},
        "sources": [{"id": "schedule/1", "origin": "synthetic"}],
        "inputs": {
            "planned": 10, "other": 0,
            "assets": [{"id": "heater", "office_id": "A", "age_years": 5,
                        "beta": 2, "eta_years": 10}],
            "horizon_years": 1, "working_days": 250, "mu": 4, "crews": 4,
            "candidates": [3, 4, 5, 6], "crew_cost": 8000, "waiting_loss": 15000,
            "wait_limit_days": 1, "quantile": .95, "budget": None, "max_wait_breach": None,
        },
        "data": {
            "resources": {"hours": 100},
            "tariffs": [{"start": "2026-01-01", "end": "2027-01-01", "office_id": "A",
                         "resource": "electricity", "unit": "kWh", "rate": 7}],
        },
    }


def analyze_stub(inputs):
    # Fixture values selected to expose which inputs actually reach the adapter.
    risks = [{"id": row["id"], "office_id": row["office_id"], "probability": .1}
             for row in inputs["assets"]]
    failures = sum(row["probability"] for row in risks)
    days = inputs["working_days"]
    failure_rate = failures / days if days else None
    arrival = inputs["planned"] + inputs["other"] + failure_rate if days else None
    queue = None
    if days:
        rho = arrival / (inputs["crews"] * inputs["mu"])
        wait = 1 / inputs["crews"]
        queue = dict(stable=rho < 1, rho=rho, p_wait=.5, mean_wait=wait,
                     mean_system=wait + .25, lq=arrival * wait, l=arrival * (wait + .25),
                     wait_breach=.1, wait_quantile=.4)
        if not queue["stable"]:
            queue = dict.fromkeys(queue) | {"stable": False, "rho": rho}
    return dict(
        model_version="analytical-stub/1", risks=risks, expected_failures=failures,
        failure_rate=failure_rate, arrival_rate=arrival, queue=queue, options=[],
        best_crews=None, assumptions=["synthetic"], limitations=["fixture values"],
    )


def energy_stub(state):
    return {"usage": [{"office_id": "A", "resource": "electricity", "unit": "kWh",
                       "start": "2026-01-01", "end": "2027-01-01",
                       "quantity": state["data"]["resources"]["hours"] * 2}]}


class ScenarioAcceptance(TestCase):
    def test_t15_snapshot_replay_and_staffing_comparison(self):
        live = snapshot()
        frozen = deepcopy(live)
        original = deepcopy(frozen)
        changes = {"inputs": {"crews": 3}}
        calls = []

        def analyze(inputs):
            calls.append(deepcopy(inputs))
            result = analyze_stub(inputs)
            inputs["assets"].clear()
            return result

        adapters = {"energy": ("energy-stub/1", energy_stub)}
        first = run(frozen, changes, analyze, adapters=adapters)
        self.assertEqual(
            calls,
            [original["inputs"], dict(original["inputs"], crews=3)],
        )
        self.assertEqual(frozen, original)
        self.assertEqual(changes, {"inputs": {"crews": 3}})
        self.assertEqual(first["versions"]["analytical"], "analytical-stub/1")
        self.assertEqual(first["baseline"]["offices"]["A"]["risks"][0]["probability"], .1)
        wait = first["comparison"]["repair_mean_wait"]
        self.assertEqual(wait["unit"], "workday")
        self.assertAlmostEqual(wait["delta"], 1 / 3 - 1 / 4)

        live["data"]["resources"]["hours"] = 120
        live["data"]["tariffs"][0]["rate"] = 9
        live["version"] = "2"
        replay = run(frozen, changes, analyze, adapters=adapters, expected_versions=first["versions"])
        self.assertEqual(
            {key: value for key, value in first.items() if key != "elapsed_seconds"},
            {key: value for key, value in replay.items() if key != "elapsed_seconds"},
        )
        new = run(live, changes, analyze, adapters=adapters)
        self.assertEqual(new["baseline"]["metrics"]["resource_cost"]["value"], 2160)
        self.assertEqual(replay["baseline"]["metrics"]["resource_cost"]["value"], 1400)
        with self.assertRaisesRegex(ValueError, "versions.energy"):
            run(frozen, changes, analyze, expected_versions=first["versions"])
        without_energy = run(frozen, changes, analyze)
        with self.assertRaisesRegex(ValueError, "versions.energy.*not present"):
            run(frozen, changes, analyze, adapters=adapters, expected_versions=without_energy["versions"])

    def test_undefined_wait_keeps_reason_and_tariff_is_independent(self):
        source = snapshot()
        tariffs = deepcopy(source["data"]["tariffs"])
        tariffs[0]["rate"] = 9
        result = run(source, {"inputs": {"crews": 2}, "data": {"tariffs": tariffs}},
                     analyze_stub, adapters={"energy": ("energy-stub/1", energy_stub)})
        wait = result["comparison"]["repair_mean_wait"]
        self.assertIsNone(wait["delta"])
        self.assertEqual(wait["variant"]["reason"], "unstable_queue")
        self.assertEqual(result["comparison"]["resource_cost"]["delta"], 400)
        self.assertEqual(result["baseline"]["series"]["resources"][0]["quantity"],
                         result["variant"]["series"]["resources"][0]["quantity"])


def stationary_demo():
    from random import Random

    from backend.simulation.events import simulate

    horizon = 30_000
    random = Random(412)
    clock = 0
    arrivals = []
    while True:
        clock += random.expovariate(.75)
        if clock > horizon:
            break
        arrivals.append({"id": str(len(arrivals)), "office_id": "A", "arrival": clock,
                         "repair_hours": random.expovariate(1)})
    return simulate({
        "mode": "stationary", "warmup_hours": 2_000, "horizon_hours": horizon, "sla_hours": 8,
        "crews": [{"id": "crew", "office_id": "A", "shifts": [[0, horizon + 100]]}],
        "arrivals": arrivals,
    })


def monte_carlo_demo():
    from backend.simulation.monte_carlo import compare

    def evaluate(state, draw, check):
        check()
        return {"restoration": draw["repair"], "cost": draw["repair"] * state["rate"]}

    return compare(
        {"rate": 100}, {"rate": 100}, evaluate, distributions={
            "repair": {
                "baseline": {"kind": "uniform", "low": 1, "high": 2},
                "variant": {"kind": "uniform", "low": 2, "high": 3},
            },
        }, metrics={
            "restoration": {"unit": "hour", "threshold": 2},
            "cost": {"unit": "RUB", "threshold": 250},
        }, seed=183, n=1000, evaluation_version="synthetic-demo/1",
    )


class DynamicAcceptance(TestCase):
    def test_t21_cascade_balance_and_unavailable_destinations(self):
        source = snapshot()
        source["data"]["offices"] = {
            key: dict(visits=visits, open_hours=1_000, operators=1, service_per_hour=1)
            for key, visits in zip("ABCD", [100, 40, 30, 20])
        }
        shares = {"A": {"B": .5, "C": .3, "D": .2}}
        result = run(source, {"data": {"closures": shares}}, analyze_stub)
        cascade = result["variant"]["cascade"]
        self.assertEqual(cascade["visits"], {"A": 0, "B": 90, "C": 60, "D": 40})
        self.assertEqual(cascade["lost_or_deferred"], 0)
        self.assertEqual(result["comparison"]["repair_rho"]["delta"], 0)
        self.assertAlmostEqual(
            result["variant"]["offices"]["B"]["customer_queue"]["metrics"]["rho"]["value"], .09
        )
        self.assertEqual(result["variant"]["offices"]["A"]["customer_queue"]["status"], "unavailable")

        unavailable = deepcopy(source["data"]["offices"])
        unavailable["D"]["available"] = False
        variant = {"offices": unavailable, "closures": dict(shares, B={"A": 1})}
        cascade = run(source, {"data": variant}, analyze_stub)["variant"]["cascade"]
        self.assertEqual(cascade["visits"], {"A": 0, "B": 0, "C": 60, "D": 0})
        self.assertEqual(cascade["lost_or_deferred"], 130)
        self.assertEqual(sum(cascade["original"].values()),
                         sum(cascade["visits"].values()) + cascade["lost_or_deferred"])
        with self.assertRaisesRegex(ValueError, "shares exceed"):
            run(source, {"data": {"closures": {"A": {"B": .6, "C": .6}}}}, analyze_stub)

    def test_t21_dispatch_through_horizon_and_censored_sla(self):
        config = {
            "horizon_hours": 8, "sla_hours": 4,
            "crews": [
                {"id": "qualified", "office_id": "B", "shifts": [[2, 12]], "skills": ["hvac"]},
                {"id": "unqualified", "office_id": "A", "shifts": [[0, 12]]},
            ],
            "deliveries": [{"at": 2, "parts": {"filter": 1}}],
            "backlog": [{"id": "backlog", "office_id": "A", "arrival": -1, "repair_hours": 2,
                         "travel_hours": 1, "priority": 2, "skill": "hvac", "parts": {"filter": 1},
                         "loss_per_hour": 100}],
            "arrivals": [
                {"id": "blocked", "office_id": "B", "arrival": 1, "repair_hours": 1,
                 "parts": {"other": 1}, "priority": 10, "loss_per_hour": 2},
                {"id": "low", "office_id": "A", "arrival": 2, "repair_hours": 2,
                 "skill": "hvac", "loss_per_hour": 10},
                {"id": "last", "office_id": "A", "arrival": 8, "repair_hours": 1},
            ],
        }
        result = run(snapshot(), {"data": {"events": config}}, analyze_stub)["variant"]["events"]
        jobs = {job["id"]: job for job in result["jobs"]}
        self.assertEqual([jobs["backlog"][key] for key in ("dispatched", "onsite", "completed")],
                         [2, 3, 5])
        self.assertEqual(jobs["backlog"]["crew_id"], "qualified")
        self.assertEqual(jobs["low"]["dispatched"], 5)
        self.assertEqual([job["id"] for job in result["unfinished"]], ["blocked", "last"])
        self.assertEqual(result["queue_area_job_hours"], 12)
        self.assertEqual(result["loss_rub"], 564)
        self.assertEqual(result["sla"]["breach_fraction_lower"], .75)
        self.assertEqual(result["sla"]["breach_fraction_upper"], 1)

    def test_t21_stationary_des_agrees_with_mm1(self):
        result = stationary_demo()
        self.assertAlmostEqual(result["mean_wait_hours"], 3, delta=.35)
        self.assertAlmostEqual(result["mean_queue_jobs"], 2.25, delta=.30)

    def test_t21_replays_paired_seed_on_1000_draws(self):
        first = monte_carlo_demo()
        second = monte_carlo_demo()
        first.pop("elapsed_seconds")
        second.pop("elapsed_seconds")
        self.assertEqual(first, second)
        self.assertEqual(first["completed_pairs"], 1000)
        self.assertAlmostEqual(first["metrics"]["restoration"]["delta"]["p99"], 1)
        self.assertEqual(first["metrics"]["restoration"]["baseline"]["exceedance"]["frequency"], 0)
        self.assertEqual(first["metrics"]["restoration"]["variant"]["exceedance"]["frequency"], 1)

    def test_t21_deadline_discards_half_pair_and_worker_can_cancel(self):
        from unittest.mock import patch

        from backend.simulation.monte_carlo import compare
        from backend.simulation.runner import Cancelled

        clock = 0

        def evaluate(state, draw, check):
            nonlocal clock
            clock += 1
            check()
            return {"cost": state}

        options = dict(distributions={}, metrics={"cost": {"unit": "RUB", "threshold": 0}},
                       seed=12, n=4, evaluation_version="demo/1")
        with patch("backend.simulation.monte_carlo.monotonic", lambda: clock):
            partial = compare(0, 1, evaluate, timeout_seconds=3, **options)
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["completed_pairs"], 1)
        self.assertEqual(partial["metrics"]["cost"]["variant"]["exceedance"]["denominator"], 1)
        with self.assertRaises(Cancelled):
            compare(0, 1, evaluate, cancelled=lambda: True, **options)
