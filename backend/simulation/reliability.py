"""Weibull reliability model (SIM-04) for asset first-failure risk and fleet aggregation.

Implements:
- Survival function R(t) = exp(-(t / eta)^beta)
- Cumulative distribution F(t) = 1 - R(t)
- Instantaneous hazard rate h(t) = (beta / eta) * (t / eta)^(beta - 1)
- Conditional first-failure probability p(t, dt) = 1 - exp(-Delta H) computed via
  log-space / log1p / expm1 to avoid division by tiny R(t), overflow, and
  subtractive cancellation for small dt.
- Asset-level and office-level expected failure aggregation preserving `id` and `office_id`.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from scipy.special import expm1

# For cumulative hazard increment delta_H > 40, exp(-delta_H) < 4.3e-18 < float64 eps / 2,
# so 1 - exp(-delta_H) rounds exactly to 1.0 in IEEE-754 double precision.
_UNIT_PROB_LOG_DELTA_H = math.log(40.0)
_ZERO_PROB_LOG_DELTA_H = -745.0
_MAX_EXPM1_ARG = 700.0

RELIABILITY_ASSUMPTIONS: tuple[str, ...] = (
    "Weibull parameters (beta, eta_years) are synthetic or expert estimates unless calibrated "
    "on historical failure records with right-censoring of surviving assets.",
    "Expected failures E[N] = sum(p_i) relies on linearity of expectation and does not require "
    "independence across assets.",
)

RELIABILITY_LIMITATIONS: tuple[str, ...] = (
    "First-failure model only: counts at most one failure per surviving asset over horizon_years; "
    "repeat failures, renewals, and repair effects require a renewal process or DES.",
    "Common-cause failures (extreme weather, supplier batch defects, power outages) are not modeled "
    "as independent Bernoulli trials; distribution of failure counts or office 'at-least-one' "
    "probabilities require an explicit dependence model.",
    "Instantaneous hazard h(t) is a rate (1/year), not a probability; for beta < 1 at age 0, "
    "h(0) is formally +inf and risk must be evaluated via the integral cumulative hazard.",
)


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _validate_non_negative(value: Any, field: str) -> float:
    if not _is_finite_number(value) or value < 0:
        raise ValueError(f"{field}: must be a finite number >= 0")
    return float(value)


def _validate_positive(value: Any, field: str) -> float:
    if not _is_finite_number(value) or value <= 0:
        raise ValueError(f"{field}: must be a finite number > 0")
    return float(value)


def _validate_non_empty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: must be a non-empty string")
    return value


def _log_cumulative_hazard(t: float, beta: float, eta: float) -> float:
    """Return ln((t / eta)^beta) for t > 0, beta > 0, eta > 0."""
    return beta * (math.log(t) - math.log(eta))


def weibull_reliability(t: float, beta: float, eta: float) -> float:
    """Survival function R(t) = exp(-(t / eta)^beta) for t >= 0, beta > 0, eta > 0."""
    t_val = _validate_non_negative(t, "t")
    b_val = _validate_positive(beta, "beta")
    e_val = _validate_positive(eta, "eta")

    if t_val == 0.0:
        return 1.0

    log_h = _log_cumulative_hazard(t_val, b_val, e_val)
    if log_h > math.log(745.0):
        return 0.0
    if log_h < _ZERO_PROB_LOG_DELTA_H:
        return 1.0
    return math.exp(-math.exp(log_h))


def weibull_cdf(t: float, beta: float, eta: float) -> float:
    """Cumulative failure probability F(t) = 1 - R(t) = -expm1(-(t / eta)^beta)."""
    t_val = _validate_non_negative(t, "t")
    b_val = _validate_positive(beta, "beta")
    e_val = _validate_positive(eta, "eta")

    if t_val == 0.0:
        return 0.0

    log_h = _log_cumulative_hazard(t_val, b_val, e_val)
    if log_h > _UNIT_PROB_LOG_DELTA_H:
        return 1.0
    if log_h < _ZERO_PROB_LOG_DELTA_H:
        return 0.0
    return min(1.0, max(0.0, -math.expm1(-math.exp(log_h))))


def weibull_hazard(t: float, beta: float, eta: float) -> float:
    """Instantaneous failure rate h(t) = (beta / eta) * (t / eta)^(beta - 1).

    Note: h(t) is an instantaneous rate in 1/time_unit, NOT a probability.
    At t == 0:
      - beta > 1 -> 0.0
      - beta == 1 -> 1.0 / eta
      - beta < 1 -> math.inf (formally infinite infant-mortality hazard; use
        `conditional_failure_probability` for finite interval risk).
    """
    t_val = _validate_non_negative(t, "t")
    b_val = _validate_positive(beta, "beta")
    e_val = _validate_positive(eta, "eta")

    if t_val == 0.0:
        if b_val < 1.0:
            return math.inf
        if b_val == 1.0:
            return 1.0 / e_val
        return 0.0

    log_rate = math.log(b_val) - math.log(e_val) + (b_val - 1.0) * (math.log(t_val) - math.log(e_val))
    if log_rate > 709.0:
        return math.inf
    if log_rate < -745.0:
        return 0.0
    return math.exp(log_rate)


def conditional_failure_probability(
    age_years: float,
    horizon_years: float,
    beta: float,
    eta_years: float,
) -> float:
    """Conditional probability of first failure in (t, t + dt] given survival to age t.

    Computes:
        p = 1 - exp(-[((t + dt) / eta)^beta - (t / eta)^beta])

    Numerically stable formulation:
    - Avoids dividing R(t + dt) / R(t), which underflows to 0.0 / 0.0 for old assets.
    - At t == 0 with beta < 1, integrates directly via (dt / eta)^beta without calling h(0).
    - For t > 0 and small dt / t, factors out (t / eta)^beta * expm1(beta * log1p(dt / t))
      in log space to prevent subtractive cancellation and intermediate overflow.
    """
    t = _validate_non_negative(age_years, "age_years")
    dt = _validate_non_negative(horizon_years, "horizon_years")
    b = _validate_positive(beta, "beta")
    eta = _validate_positive(eta_years, "eta_years")

    if dt == 0.0:
        return 0.0

    if t == 0.0:
        log_delta_h = b * (math.log(dt) - math.log(eta))
    else:
        ratio = dt / t
        u = b * math.log1p(ratio)
        if u > _MAX_EXPM1_ARG:
            # ((t + dt)/t)^beta >> 1, so (t/eta)^beta is negligible below float64 precision.
            log_delta_h = b * (math.log(t + dt) - math.log(eta))
        elif u > 0.0:
            log_delta_h = b * (math.log(t) - math.log(eta)) + math.log(math.expm1(u))
        else:
            # Extreme tiny ratio where beta * log1p(dt / t) underflows in float64:
            # first-order Taylor delta_H ~ (beta / eta) * (t / eta)^(beta - 1) * dt.
            log_delta_h = (
                math.log(b)
                + (b - 1.0) * math.log(t)
                - b * math.log(eta)
                + math.log(dt)
            )

    if log_delta_h > _UNIT_PROB_LOG_DELTA_H:
        return 1.0
    if log_delta_h < _ZERO_PROB_LOG_DELTA_H:
        return 0.0

    delta_h = math.exp(log_delta_h)
    return min(1.0, max(0.0, -float(expm1(-delta_h))))


def evaluate_assets_reliability(
    assets: Sequence[dict[str, Any]],
    horizon_years: float,
    *,
    parameter_origin: str = "synthetic_or_expert",
) -> dict[str, Any]:
    """Compute per-asset conditional failure probabilities and expected failures.

    Preserves `id` and `office_id` links for downstream mapping and simulation.
    Does not mutate input dicts or lists.
    """
    if isinstance(assets, (str, bytes)) or not isinstance(assets, Sequence):
        raise ValueError("assets: must be a list of asset records")
    horizon = _validate_non_negative(horizon_years, "horizon_years")
    origin = _validate_non_empty_str(parameter_origin, "parameter_origin")

    seen_ids: set[str] = set()
    risks: list[dict[str, Any]] = []

    for idx, asset in enumerate(assets):
        if not isinstance(asset, dict):
            raise ValueError(f"assets[{idx}]: must be a dict")

        for req_key in ("id", "office_id", "age_years", "beta", "eta_years"):
            if req_key not in asset:
                raise ValueError(f"assets[{idx}].{req_key}: missing required field")

        asset_id = _validate_non_empty_str(asset["id"], f"assets[{idx}].id")
        if asset_id in seen_ids:
            raise ValueError(f"assets[{idx}].id: duplicate asset id {asset_id!r}")
        seen_ids.add(asset_id)

        office_id = _validate_non_empty_str(asset["office_id"], f"assets[{idx}].office_id")
        age = _validate_non_negative(asset["age_years"], f"assets[{idx}].age_years")
        beta = _validate_positive(asset["beta"], f"assets[{idx}].beta")
        eta = _validate_positive(asset["eta_years"], f"assets[{idx}].eta_years")

        unit = asset.get("risk_unit", "assembly")
        if unit not in ("assembly", "physical_unit"):
            raise ValueError(f"assets[{idx}].risk_unit: unknown risk unit")
        quantity = asset.get("quantity")
        if unit == "physical_unit" and (type(quantity) is not int or quantity < 1):
            raise ValueError(f"assets[{idx}].quantity: physical unit count unavailable")
        effective = quantity if unit == "physical_unit" else 1
        prob = conditional_failure_probability(age, horizon, beta, eta)
        risks.append(
            {
                "id": asset_id,
                "office_id": office_id,
                "probability": prob,
                "q_effective": effective,
            }
        )

    expected_failures = math.fsum(item["probability"] * item["q_effective"] for item in risks)

    return {
        "risks": risks,
        "expected_failures": expected_failures,
        "by_office": aggregate_office_risks(risks),
        "horizon_years": horizon,
        "parameter_origin": origin,
        "assumptions": list(RELIABILITY_ASSUMPTIONS),
        "limitations": list(RELIABILITY_LIMITATIONS),
    }


def aggregate_office_risks(risks: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Aggregate asset-level failure risks by `office_id` for map layers (MAP-03).

    Reports expected failure count (valid without independence) and maximum single-asset
    probability per office. Intentionally does NOT compute `1 - prod(1 - p_i)` as a
    default office failure probability because that requires assuming independence across
    co-located assets subject to common causes.
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in risks:
        office_id = item["office_id"]
        grouped.setdefault(office_id, []).append(item)

    summary: dict[str, dict[str, Any]] = {}
    for office_id, office_items in grouped.items():
        probs = [float(item["probability"]) for item in office_items]
        summary[office_id] = {
            "office_id": office_id,
            "asset_count": len(office_items),
            "expected_failures": math.fsum(float(item["probability"]) * item.get("q_effective", 1) for item in office_items),
            "max_asset_probability": max(probs) if probs else 0.0,
            "asset_ids": [item["id"] for item in office_items],
        }
    return summary
