"""Autonomous analytical core of the Simulation Engine (SIM-02, SIM-03, SIM-04).

Public contract entry point: `analyze(inputs)`.
Reads `inputs` without mutation, validates types/units/ranges, computes Weibull
first-failure risks over the calendar horizon, converts expected failures to
workday arrival rates, evaluates the current M/M/c queue, and evaluates crew
staffing economics across all `candidates` with budget and SLA constraints.
"""

from __future__ import annotations

import math
from typing import Any

from .queueing import mmc_metrics
from .reliability import (
    RELIABILITY_ASSUMPTIONS,
    RELIABILITY_LIMITATIONS,
    evaluate_assets_reliability,
)

MODEL_VERSION = "sim-analytics/1.0.0"

_REQUIRED_INPUT_KEYS: tuple[str, ...] = (
    "planned",
    "other",
    "assets",
    "horizon_years",
    "working_days",
    "mu",
    "crews",
    "candidates",
    "crew_cost",
    "waiting_loss",
    "wait_limit_days",
    "quantile",
    "budget",
    "max_wait_breach",
)

_BASE_ASSUMPTIONS: tuple[str, ...] = (
    "Queueing uses stationary M/M/c (Poisson arrivals, exponential service, homogeneous crews, "
    "FCFS, unbounded queue) in workday units.",
    "Arrival components (planned, other, failure_rate) are non-overlapping workday flows; "
    "failure_rate = expected_failures / working_days is a quasi-stationary average rate.",
    "Crew economics J(c) = c * K + h * lambda * W_q(c) applies Little's Law (L_q = lambda * W_q) "
    "to queue waiting losses; service-time losses and travel double-counting are excluded.",
    "Budget constraint applies to daily crew staffing spend (c * crew_cost <= budget); "
    "crew skill/competency constraints are enforced by the caller when preparing candidates.",
    "All monetary and queueing metrics are returned unrounded; rounding is applied only on display.",
    *RELIABILITY_ASSUMPTIONS,
)

_BASE_LIMITATIONS: tuple[str, ...] = (
    "Stationary M/M/c does not provide exact single-ticket ETA and does not model priorities, "
    "shifts, travel dispatch, spare parts, or transient crisis backlogs (use DES for those).",
    "SLA wait_breach = P(waiting_time > wait_limit_days) covers queue wait only, not total "
    "restoration time (wait + travel + repair).",
    "Economic optimum is a decision-support indicator, not an automatic staffing/hiring action.",
    *RELIABILITY_LIMITATIONS,
)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _require_non_negative_number(data: dict[str, Any], field: str) -> float:
    value = data[field]
    if not _is_finite_number(value) or value < 0:
        raise ValueError(f"{field}: must be a finite number >= 0")
    return float(value)


def _require_positive_number(data: dict[str, Any], field: str) -> float:
    value = data[field]
    if not _is_finite_number(value) or value <= 0:
        raise ValueError(f"{field}: must be a finite number > 0")
    return float(value)


def _require_positive_int(data: dict[str, Any], field: str) -> int:
    value = data[field]
    if not _is_int(value) or value < 1:
        raise ValueError(f"{field}: must be an integer >= 1")
    return int(value)


def validate_inputs(inputs: Any) -> dict[str, Any]:
    """Validate contract `inputs` without mutating it and return normalized values."""
    if not isinstance(inputs, dict):
        raise ValueError("inputs: must be a dict with string keys")
    for key in inputs:
        if not isinstance(key, str):
            raise ValueError(f"inputs: all keys must be strings, got {type(key).__name__}")

    for field in _REQUIRED_INPUT_KEYS:
        if field not in inputs:
            raise ValueError(f"{field}: missing required field")

    planned = _require_non_negative_number(inputs, "planned")
    other = _require_non_negative_number(inputs, "other")

    assets = inputs["assets"]
    if not isinstance(assets, list):
        raise ValueError("assets: must be a list of asset dicts")

    horizon_years = _require_non_negative_number(inputs, "horizon_years")
    working_days = _require_non_negative_number(inputs, "working_days")
    if horizon_years == 0.0 and working_days > 0.0:
        raise ValueError("working_days: must be 0 when horizon_years is 0")

    mu = _require_positive_number(inputs, "mu")
    crews = _require_positive_int(inputs, "crews")

    raw_candidates = inputs["candidates"]
    if not isinstance(raw_candidates, list):
        raise ValueError("candidates: must be a list of unique integers >= 1")
    candidates: list[int] = []
    seen_candidates: set[int] = set()
    for idx, cand in enumerate(raw_candidates):
        if not _is_int(cand) or cand < 1:
            raise ValueError(f"candidates[{idx}]: must be an integer >= 1")
        if cand in seen_candidates:
            raise ValueError(f"candidates[{idx}]: duplicate candidate crew count {cand}")
        seen_candidates.add(cand)
        candidates.append(int(cand))

    crew_cost = _require_non_negative_number(inputs, "crew_cost")
    waiting_loss = _require_non_negative_number(inputs, "waiting_loss")
    wait_limit_days = _require_non_negative_number(inputs, "wait_limit_days")

    quantile_raw = inputs["quantile"]
    if not _is_finite_number(quantile_raw) or not (0.0 < quantile_raw < 1.0):
        raise ValueError("quantile: must be a finite number strictly between 0 and 1")
    quantile = float(quantile_raw)

    budget_raw = inputs["budget"]
    if budget_raw is None:
        budget: float | None = None
    elif _is_finite_number(budget_raw) and budget_raw >= 0:
        budget = float(budget_raw)
    else:
        raise ValueError("budget: must be null or a finite number >= 0")

    max_wait_breach_raw = inputs["max_wait_breach"]
    if max_wait_breach_raw is None:
        max_wait_breach: float | None = None
    elif _is_finite_number(max_wait_breach_raw) and 0.0 <= max_wait_breach_raw <= 1.0:
        max_wait_breach = float(max_wait_breach_raw)
    else:
        raise ValueError("max_wait_breach: must be null or a finite number in [0, 1]")

    return {
        "planned": planned,
        "other": other,
        "assets": assets,
        "horizon_years": horizon_years,
        "working_days": working_days,
        "mu": mu,
        "crews": crews,
        "candidates": candidates,
        "crew_cost": crew_cost,
        "waiting_loss": waiting_loss,
        "wait_limit_days": wait_limit_days,
        "quantile": quantile,
        "budget": budget,
        "max_wait_breach": max_wait_breach,
    }


def evaluate_crew_options(
    *,
    arrival_rate: float,
    service_rate: float,
    candidates: list[int],
    crew_cost: float,
    waiting_loss: float,
    wait_limit_days: float,
    quantile: float,
    budget: float | None,
    max_wait_breach: float | None,
) -> tuple[list[dict[str, Any]], int | None]:
    """Evaluate all candidate crew counts under SIM-03 economics, budget, and SLA.

    Preserves every candidate in `options` (including unstable and infeasible ones)
    for sensitivity and stacked-cost plotting. Selects `best_crews` as the feasible
    candidate with minimum `total_cost`, breaking exact ties by smaller `crews`.
    """
    options: list[dict[str, Any]] = []
    best_option: dict[str, Any] | None = None

    for c in candidates:
        q = mmc_metrics(
            arrival_rate=arrival_rate,
            service_rate=service_rate,
            crews=c,
            wait_limit_days=wait_limit_days,
            quantile=quantile,
        )
        staffing_cost = c * crew_cost

        if q["stable"]:
            delay_cost: float | None = waiting_loss * q["lq"]
            total_cost: float | None = staffing_cost + delay_cost
            budget_ok = budget is None or staffing_cost <= budget
            sla_ok = max_wait_breach is None or q["wait_breach"] <= max_wait_breach
            feasible = budget_ok and sla_ok
        else:
            delay_cost = None
            total_cost = None
            feasible = False

        option = {
            "crews": c,
            "queue": q,
            "staffing_cost": staffing_cost,
            "delay_cost": delay_cost,
            "total_cost": total_cost,
            "feasible": feasible,
        }
        options.append(option)

        if feasible:
            if best_option is None or (
                option["total_cost"],
                option["crews"],
            ) < (
                best_option["total_cost"],
                best_option["crews"],
            ):
                best_option = option

    best_crews = best_option["crews"] if best_option is not None else None
    return options, best_crews


def analyze(inputs: dict[str, Any]) -> dict[str, Any]:
    """Run the analytical Simulation Engine pipeline (SIM-02, SIM-03, SIM-04).

    Accepts the contract `inputs` dict (without mutating it) and returns a dict with
    keys: model_version, risks, expected_failures, failure_rate, arrival_rate, queue,
    options, best_crews, assumptions, limitations.
    """
    norm = validate_inputs(inputs)

    reliability_result = evaluate_assets_reliability(
        assets=norm["assets"],
        horizon_years=norm["horizon_years"],
    )
    risks = reliability_result["risks"]
    expected_failures = reliability_result["expected_failures"]

    assumptions = list(_BASE_ASSUMPTIONS)
    limitations = list(_BASE_LIMITATIONS)

    if norm["horizon_years"] > 0.0 and any(
        norm["horizon_years"] >= float(asset["eta_years"]) for asset in norm["assets"]
    ):
        limitations.append(
            "horizon_years >= eta_years for at least one asset: first-failure truncation "
            "(at most 1 failure per asset) may underestimate repeat-failure demand over long horizons."
        )

    if norm["working_days"] == 0.0:
        limitations.append(
            "working_days is 0: workday rates (failure_rate, arrival_rate), stationary queue "
            "metrics, and crew optimization are undefined (null/empty); calendar risk is computed."
        )
        return {
            "model_version": MODEL_VERSION,
            "risks": risks,
            "expected_failures": expected_failures,
            "failure_rate": None,
            "arrival_rate": None,
            "queue": None,
            "options": [],
            "best_crews": None,
            "assumptions": assumptions,
            "limitations": limitations,
        }

    failure_rate = expected_failures / norm["working_days"]
    arrival_rate = norm["planned"] + norm["other"] + failure_rate

    queue = mmc_metrics(
        arrival_rate=arrival_rate,
        service_rate=norm["mu"],
        crews=norm["crews"],
        wait_limit_days=norm["wait_limit_days"],
        quantile=norm["quantile"],
    )

    options, best_crews = evaluate_crew_options(
        arrival_rate=arrival_rate,
        service_rate=norm["mu"],
        candidates=norm["candidates"],
        crew_cost=norm["crew_cost"],
        waiting_loss=norm["waiting_loss"],
        wait_limit_days=norm["wait_limit_days"],
        quantile=norm["quantile"],
        budget=norm["budget"],
        max_wait_breach=norm["max_wait_breach"],
    )

    if not queue["stable"]:
        limitations.append(
            f"Current crew configuration (crews={norm['crews']}) is unstable "
            f"(rho={queue['rho']:.6g} >= 1): no finite stationary waiting time exists."
        )
    if best_crews is None:
        limitations.append(
            "No feasible crew count found among candidates under stability, budget, and SLA limits."
        )

    return {
        "model_version": MODEL_VERSION,
        "risks": risks,
        "expected_failures": expected_failures,
        "failure_rate": failure_rate,
        "arrival_rate": arrival_rate,
        "queue": queue,
        "options": options,
        "best_crews": best_crews,
        "assumptions": assumptions,
        "limitations": limitations,
    }
