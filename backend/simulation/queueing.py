"""Stationary queueing models (SIM-02): M/M/1, M/M/c with numerically stable Erlang C,
M/G/1 Pollaczek-Khinchine helper, and historical rate estimation.

Time unit convention: all rates (arrival_rate, service_rate) are expressed per the
same time unit (workdays in the Post Energy Intelligence analytical contract), and
resulting times (mean_wait, mean_system, wait_quantile) are in that same unit.
"""

from __future__ import annotations

import math
import sys
from typing import Any, Sequence

# Guard against floating-point representation artifacts at rho == 1 (e.g., 3 * 0.1 != 0.3).
_STABILITY_REL_EPS = 4.0 * sys.float_info.epsilon


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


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


def _validate_crews(value: Any, field: str = "crews") -> int:
    if not _is_int(value) or value < 1:
        raise ValueError(f"{field}: must be an integer >= 1")
    return int(value)


def _validate_quantile(value: Any, field: str = "quantile") -> float:
    if not _is_finite_number(value) or not (0.0 < value < 1.0):
        raise ValueError(f"{field}: must be a finite number strictly between 0 and 1")
    return float(value)


def _is_unstable(arrival_rate: float, service_rate: float, crews: int) -> bool:
    capacity = crews * service_rate
    if arrival_rate >= capacity:
        return True
    # Catch IEEE-754 boundary rounding where mathematically arrival_rate == crews * service_rate
    # (for example arrival_rate=0.3, service_rate=0.1, crews=3).
    return (capacity - arrival_rate) <= _STABILITY_REL_EPS * capacity


def erlang_b_from_traffic(offered_traffic: float, crews: int) -> float:
    """Compute Erlang B blocking probability B(c, a) via stable upward recurrence.

    Recurrence:
        B(0, a) = 1
        B(k, a) = (a * B(k - 1, a)) / (k + a * B(k - 1, a))

    Since B(k, a) stays in [0, 1] at every step, this avoids factorial and power
    overflow even for large crew counts (c > 170).
    """
    a = _validate_non_negative(offered_traffic, "offered_traffic")
    c = _validate_crews(crews, "crews")
    if a == 0.0:
        return 0.0
    b = 1.0
    for k in range(1, c + 1):
        ab = a * b
        b = ab / (k + ab)
    return b


def erlang_c(arrival_rate: float, service_rate: float, crews: int) -> float:
    """Compute Erlang C waiting probability P_wait for a stable M/M/c queue.

    Uses the exact identity relating Erlang C to Erlang B:
        C(c, a) = B(c, a) / ((1 - rho) + rho * B(c, a))

    Both terms in the denominator are strictly non-negative for rho < 1,
    eliminating both factorial overflow and subtractive cancellation.
    Raises ValueError if the queue is unstable (arrival_rate >= crews * service_rate).
    """
    lam = _validate_non_negative(arrival_rate, "arrival_rate")
    mu = _validate_positive(service_rate, "service_rate")
    c = _validate_crews(crews, "crews")

    if _is_unstable(lam, mu, c):
        raise ValueError("arrival_rate: unstable queue (arrival_rate >= crews * service_rate)")

    if lam == 0.0:
        return 0.0

    a = lam / mu
    rho = a / c
    b = erlang_b_from_traffic(a, c)
    one_minus_rho = 1.0 - rho
    p_wait = b / (one_minus_rho + rho * b)
    return min(1.0, max(0.0, p_wait))


def wait_exceedance_probability(
    p_wait: float,
    arrival_rate: float,
    service_rate: float,
    crews: int,
    wait_limit_days: float,
) -> float:
    """Compute P(waiting_time > t) = P_wait * exp(-(c * mu - lambda) * t) for t >= 0.

    Note: applies strictly to queue waiting time W_q, NOT total system time
    (waiting + travel + repair).
    """
    if not _is_finite_number(p_wait) or not (0.0 <= p_wait <= 1.0):
        raise ValueError("p_wait: must be a finite number in [0, 1]")
    lam = _validate_non_negative(arrival_rate, "arrival_rate")
    mu = _validate_positive(service_rate, "service_rate")
    c = _validate_crews(crews, "crews")
    limit = _validate_non_negative(wait_limit_days, "wait_limit_days")

    if _is_unstable(lam, mu, c):
        raise ValueError("arrival_rate: unstable queue (arrival_rate >= crews * service_rate)")

    if p_wait == 0.0:
        return 0.0
    if limit == 0.0:
        return float(p_wait)

    excess_rate = c * mu - lam
    exponent = -excess_rate * limit
    if exponent < -745.0:
        return 0.0
    return min(1.0, max(0.0, float(p_wait) * math.exp(exponent)))


def wait_quantile(
    p_wait: float,
    arrival_rate: float,
    service_rate: float,
    crews: int,
    quantile: float,
) -> float:
    """Compute waiting time quantile Q(p) accounting for the point mass (1 - P_wait) at 0.

    Q(p) = 0                                         if p <= 1 - P_wait
    Q(p) = -ln((1 - p) / P_wait) / (c * mu - lambda) otherwise
    """
    if not _is_finite_number(p_wait) or not (0.0 <= p_wait <= 1.0):
        raise ValueError("p_wait: must be a finite number in [0, 1]")
    lam = _validate_non_negative(arrival_rate, "arrival_rate")
    mu = _validate_positive(service_rate, "service_rate")
    c = _validate_crews(crews, "crews")
    q = _validate_quantile(quantile, "quantile")

    if _is_unstable(lam, mu, c):
        raise ValueError("arrival_rate: unstable queue (arrival_rate >= crews * service_rate)")

    tail_prob = 1.0 - q
    if p_wait == 0.0 or tail_prob >= p_wait:
        return 0.0

    excess_rate = c * mu - lam
    return -math.log(tail_prob / p_wait) / excess_rate


def _unstable_queue_result(rho: float) -> dict[str, Any]:
    return {
        "stable": False,
        "rho": max(1.0, float(rho)),
        "p_wait": None,
        "mean_wait": None,
        "mean_system": None,
        "lq": None,
        "l": None,
        "wait_breach": None,
        "wait_quantile": None,
    }


def mm1_metrics(
    arrival_rate: float,
    service_rate: float,
    wait_limit_days: float = 0.0,
    quantile: float = 0.95,
) -> dict[str, Any]:
    """Compute stationary M/M/1 queue metrics (SIM-02, section 2.1).

    Distinguishes waiting time in queue (`mean_wait`) from total time in system
    (`mean_system = mean_wait + 1 / mu`). At arrival_rate = 0, returns mean_wait = 0
    and mean_system = 1 / mu. When arrival_rate >= service_rate, returns an unstable
    state with `rho` preserved and other numeric indicators set to None.
    """
    lam = _validate_non_negative(arrival_rate, "arrival_rate")
    mu = _validate_positive(service_rate, "service_rate")
    limit = _validate_non_negative(wait_limit_days, "wait_limit_days")
    q = _validate_quantile(quantile, "quantile")

    rho = lam / mu
    if _is_unstable(lam, mu, 1):
        return _unstable_queue_result(rho)

    if lam == 0.0:
        return {
            "stable": True,
            "rho": 0.0,
            "p_wait": 0.0,
            "mean_wait": 0.0,
            "mean_system": 1.0 / mu,
            "lq": 0.0,
            "l": 0.0,
            "wait_breach": 0.0,
            "wait_quantile": 0.0,
        }

    excess = mu - lam
    p_wait = rho
    mean_system = 1.0 / excess
    mean_wait = lam / (mu * excess)
    lq = lam * mean_wait
    l = lam * mean_system
    breach = wait_exceedance_probability(p_wait, lam, mu, 1, limit)
    q_val = wait_quantile(p_wait, lam, mu, 1, q)

    return {
        "stable": True,
        "rho": rho,
        "p_wait": p_wait,
        "mean_wait": mean_wait,
        "mean_system": mean_system,
        "lq": lq,
        "l": l,
        "wait_breach": breach,
        "wait_quantile": q_val,
    }


def mmc_metrics(
    arrival_rate: float,
    service_rate: float,
    crews: int,
    wait_limit_days: float = 0.0,
    quantile: float = 0.95,
) -> dict[str, Any]:
    """Compute stationary M/M/c queue metrics with numerically stable Erlang C (SIM-02).

    For `crews == 1`, results match `mm1_metrics`.
    At `arrival_rate == 0`, returns `mean_wait = 0.0` and `mean_system = 1.0 / mu`.
    At `arrival_rate >= crews * service_rate`, returns `stable = False`, preserves `rho`,
    and sets all remaining numeric queue metrics to None.
    """
    lam = _validate_non_negative(arrival_rate, "arrival_rate")
    mu = _validate_positive(service_rate, "service_rate")
    c = _validate_crews(crews, "crews")
    limit = _validate_non_negative(wait_limit_days, "wait_limit_days")
    q = _validate_quantile(quantile, "quantile")

    rho = lam / (c * mu)
    if _is_unstable(lam, mu, c):
        return _unstable_queue_result(rho)

    if lam == 0.0:
        return {
            "stable": True,
            "rho": 0.0,
            "p_wait": 0.0,
            "mean_wait": 0.0,
            "mean_system": 1.0 / mu,
            "lq": 0.0,
            "l": 0.0,
            "wait_breach": 0.0,
            "wait_quantile": 0.0,
        }

    p_wait = erlang_c(lam, mu, c)
    excess = c * mu - lam
    mean_wait = p_wait / excess
    mean_system = mean_wait + (1.0 / mu)
    lq = lam * mean_wait
    l = lam * mean_system
    breach = wait_exceedance_probability(p_wait, lam, mu, c, limit)
    q_val = wait_quantile(p_wait, lam, mu, c, q)

    return {
        "stable": True,
        "rho": rho,
        "p_wait": p_wait,
        "mean_wait": mean_wait,
        "mean_system": mean_system,
        "lq": lq,
        "l": l,
        "wait_breach": breach,
        "wait_quantile": q_val,
    }


def mg1_pollaczek_khinchine(
    arrival_rate: float,
    mean_service_time: float,
    second_moment_service_time: float,
) -> dict[str, Any]:
    """Compute M/G/1 FCFS mean waiting metrics via Pollaczek-Khinchine (SIM-02 §2.3).

    Applicable ONLY to single-server FCFS queues with finite second moment E[S^2] >= E[S]^2.
    Do NOT extrapolate this formula to multi-server M/G/c queues or priority disciplines.
    """
    lam = _validate_non_negative(arrival_rate, "arrival_rate")
    e_s = _validate_positive(mean_service_time, "mean_service_time")
    e_s2 = _validate_positive(second_moment_service_time, "second_moment_service_time")

    if e_s2 + _STABILITY_REL_EPS * (e_s * e_s) < e_s * e_s:
        raise ValueError("second_moment_service_time: must be >= mean_service_time**2")

    rho = lam * e_s
    if rho >= 1.0 or (1.0 - rho) <= _STABILITY_REL_EPS:
        return {
            "stable": False,
            "rho": max(1.0, rho),
            "mean_wait": None,
            "mean_system": None,
            "lq": None,
            "l": None,
        }

    mean_wait = (lam * e_s2) / (2.0 * (1.0 - rho))
    mean_system = mean_wait + e_s
    return {
        "stable": True,
        "rho": rho,
        "mean_wait": mean_wait,
        "mean_system": mean_system,
        "lq": lam * mean_wait,
        "l": lam * mean_system,
    }


def estimate_rates_from_history(
    arrivals_count: int,
    observation_period: float,
    service_durations: Sequence[float],
    *,
    time_unit: str = "workday",
    hours_per_workday: float = 8.0,
    min_sample_size: int = 30,
) -> dict[str, Any]:
    """Estimate arrival rate lambda and service rate mu from historical records (§2.3).

    - lambda_hat = arrivals_count / observation_period, where observation_period is the
      active observation/availability window in `time_unit` (e.g., workdays).
    - mu_hat = 1 / mean(service_durations), where each duration is the ACTUAL busy time
      of a crew on a job (including travel only if travel is part of crew service time),
      NEVER the total elapsed time from ticket creation to closure (which double-counts
      queue waiting).

    Small samples (`len(service_durations) < min_sample_size`) are explicitly flagged
    so callers mark parameters as expert/preliminary rather than validated statistics.
    """
    if not _is_int(arrivals_count) or arrivals_count < 0:
        raise ValueError("arrivals_count: must be an integer >= 0")
    obs_t = _validate_positive(observation_period, "observation_period")
    hours = _validate_positive(hours_per_workday, "hours_per_workday")
    if not _is_int(min_sample_size) or min_sample_size < 1:
        raise ValueError("min_sample_size: must be an integer >= 1")
    if not isinstance(time_unit, str) or not time_unit.strip():
        raise ValueError("time_unit: must be a non-empty string")
    if isinstance(service_durations, (str, bytes)) or not isinstance(service_durations, Sequence):
        raise ValueError("service_durations: must be a non-empty sequence of positive numbers")
    if len(service_durations) == 0:
        raise ValueError("service_durations: must not be empty")

    validated_durations: list[float] = []
    for idx, duration in enumerate(service_durations):
        validated_durations.append(_validate_positive(duration, f"service_durations[{idx}]"))

    sample_size = len(validated_durations)
    mean_service_time = math.fsum(validated_durations) / sample_size
    arrival_rate = arrivals_count / obs_t
    service_rate = 1.0 / mean_service_time

    is_small_sample = sample_size < min_sample_size
    warnings: list[str] = []
    if is_small_sample:
        warnings.append(
            f"Small service-duration sample (n={sample_size} < {min_sample_size}): "
            "mark estimated parameters as expert/preliminary and check dispersion/seasonality."
        )

    return {
        "arrival_rate": arrival_rate,
        "service_rate": service_rate,
        "mean_service_time": mean_service_time,
        "arrivals_count": arrivals_count,
        "observation_period": obs_t,
        "sample_size": sample_size,
        "time_unit": time_unit,
        "hours_per_workday": hours,
        "parameter_origin": "expert_small_sample" if is_small_sample else "historical_estimate",
        "is_small_sample": is_small_sample,
        "warnings": warnings,
        "methodology_notes": [
            "observation_period measures active availability/observation window in the chosen time unit.",
            "service_durations must reflect actual crew busy time (include travel if part of service), "
            "not total elapsed time from creation to closure.",
            "Segment rates by region, crew competency, and work type; nights/weekends are modeled separately.",
        ],
    }
