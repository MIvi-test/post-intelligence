"""Paired Monte Carlo with common uniforms and bounded, cooperative execution."""

from copy import deepcopy
from math import floor, fsum, log1p, sqrt
from random import Random
from statistics import median
from time import monotonic

import numpy as np

from .runner import Cancelled, _integer, _known, _name, _number, _record


MODEL_VERSION = "monte-carlo/1"
DRAW_ALGORITHM = "python-mt19937-random-inverse-cdf/1"


class _Deadline(Exception):
    pass


def _draw_function(spec, field):
    spec = _record(spec, field)
    kind = spec.get("kind")
    if kind == "fixed":
        _known(spec, {"kind", "value"}, field)
        value = _number(spec.get("value"), f"{field}.value")
        return lambda _: value
    if kind == "bernoulli":
        _known(spec, {"kind", "p"}, field)
        chance = _number(spec.get("p"), f"{field}.p", maximum=1)
        return lambda u: int(u < chance)
    if kind == "exponential":
        _known(spec, {"kind", "mean"}, field)
        mean = _number(spec.get("mean"), f"{field}.mean")
        return lambda u: -mean * log1p(-u)
    if kind in ("uniform", "triangular"):
        allowed = {"kind", "low", "high", "mode"} if kind == "triangular" else {"kind", "low", "high"}
        _known(spec, allowed, field)
        low = _number(spec.get("low"), f"{field}.low")
        high = _number(spec.get("high"), f"{field}.high", minimum=low)
        if kind == "uniform":
            return lambda u: low + (high - low) * u
        mode = _number(spec.get("mode"), f"{field}.mode", minimum=low, maximum=high)
        if low == high:
            return lambda _: low
        width = high - low
        pivot = (mode - low) / width

        def triangular(u):
            if u < pivot:
                return low + width * sqrt(u * pivot)
            return high - width * sqrt((1 - u) * (1 - pivot))

        return triangular
    raise ValueError(f"{field}.kind: unsupported distribution")


def _prepare_draws(distributions):
    draws = []
    for name, spec in sorted(_record(distributions, "distributions").items()):
        field = f"distributions.{_name(name, 'distributions')}"
        _record(spec, field)
        if "baseline" in spec or "variant" in spec:
            _known(spec, {"baseline", "variant"}, field)
            draws.append((name, _draw_function(spec.get("baseline"), f"{field}.baseline"),
                          _draw_function(spec.get("variant"), f"{field}.variant")))
        else:
            draw = _draw_function(spec, field)
            draws.append((name, draw, draw))
    return draws


def _quantile(ordered, p):
    index = p * (len(ordered) - 1)
    low = floor(index)
    return (ordered[low] if low + 1 == len(ordered)
            else ordered[low] + (ordered[low + 1] - ordered[low]) * (index - low))


def _summary(values, denominator, threshold, unit):
    ordered = np.sort(np.asarray(values, dtype=object), kind="stable").tolist()
    count = len(values)
    summary = {
        "unit": unit, "count": count, "missing": denominator - count,
        "mean": fsum(value / count for value in values) if count else None,
        "median": median(ordered) if count else None,
        "p95": _quantile(ordered, .95) if count else None,
        "p99": _quantile(ordered, .99) if count else None,
        "min": ordered[0] if count else None, "max": ordered[-1] if count else None,
    }
    if threshold is not None:
        exceeds = sum(value > threshold for value in values)
        summary["exceedance"] = {
            "threshold": threshold, "count": exceeds, "denominator": denominator,
            "frequency": exceeds / denominator if count == denominator else None,
            "lower": exceeds / denominator,
            "upper": (exceeds + denominator - count) / denominator,
        }
    return summary


def compare(baseline, variant, evaluate, *, distributions, metrics, seed, n,
            evaluation_version, max_runs=10_000, cancelled=None, timeout_seconds=None):
    """Pair evaluations. A deadline yields coverage only for fully completed pairs."""
    start = monotonic()
    if type(seed) is not int:
        raise ValueError("seed: expected an integer")
    n = _integer(n, "n")
    if n > _integer(max_runs, "max_runs"):
        raise ValueError("n: run limit exceeded")
    _name(evaluation_version, "evaluation_version")
    if not callable(evaluate):
        raise ValueError("evaluate: expected callable")
    if cancelled is not None and not callable(cancelled):
        raise ValueError("cancelled: expected callable")
    deadline = None if timeout_seconds is None else start + _number(timeout_seconds, "timeout_seconds")

    def check():
        if cancelled is not None and cancelled():
            raise Cancelled("Monte Carlo cancelled")
        if deadline is not None and monotonic() >= deadline:
            raise _Deadline

    draws = _prepare_draws(distributions)
    declared = {}
    for key, spec in _record(metrics, "metrics").items():
        field = f"metrics.{_name(key, 'metrics')}"
        _known(_record(spec, field), {"unit", "threshold"}, field)
        unit = _name(spec.get("unit"), f"{field}.unit")
        threshold = spec.get("threshold")
        if threshold is not None:
            _number(threshold, f"{field}.threshold", minimum=float("-inf"))
        declared[key] = unit, threshold
    if not declared:
        raise ValueError("metrics: declare at least one metric")
    samples = {key: ([], [], []) for key in declared}
    random = Random(seed)
    states = (deepcopy(baseline), deepcopy(variant))
    completed = 0
    for _ in range(n):
        try:
            check()
            left, right = {}, {}
            for index, (name, before, after) in enumerate(draws):
                if index % 128 == 0:
                    check()
                u = random.random()
                left[name] = _number(before(u), f"draws.baseline.{name}")
                right[name] = _number(after(u), f"draws.variant.{name}")
            first = _record(evaluate(deepcopy(states[0]), left, check), "evaluate.baseline")
            check()
            second = _record(evaluate(deepcopy(states[1]), right, check), "evaluate.variant")
            check()
        except _Deadline:
            break
        for key, (base_values, variant_values, deltas) in samples.items():
            if key not in first or key not in second:
                raise ValueError(f"evaluate.{key}: return the declared metric or explicit null")
            a, b = first[key], second[key]
            if a is not None:
                base_values.append(_number(a, f"evaluate.baseline.{key}", minimum=float("-inf")))
            if b is not None:
                variant_values.append(_number(b, f"evaluate.variant.{key}", minimum=float("-inf")))
            if a is not None and b is not None:
                deltas.append(_number(b - a, f"evaluate.delta.{key}", minimum=float("-inf")))
        completed += 1
    if not completed:
        raise TimeoutError("Monte Carlo deadline elapsed before any pair completed")
    if cancelled is not None and cancelled():
        raise Cancelled("Monte Carlo cancelled")
    status = "succeeded" if completed == n else "partial"
    summaries = {}
    missing = {}
    for key, (unit, threshold) in declared.items():
        base_values, variant_values, deltas = samples[key]
        summaries[key] = {
            "baseline": _summary(base_values, completed, threshold, unit),
            "variant": _summary(variant_values, completed, threshold, unit),
            "delta": _summary(deltas, completed, None, unit),
        }
        missing_sides = [side for side, summary in summaries[key].items() if not summary["count"]]
        if missing_sides:
            missing[key] = missing_sides
    return {
        "status": status, "partial_reason": "deadline" if status == "partial" else None,
        "model_version": MODEL_VERSION, "evaluation_version": evaluation_version,
        "algorithm": DRAW_ALGORITHM, "seed": seed, "n": n, "completed_pairs": completed,
        "coverage": completed / n, "distributions": deepcopy(distributions),
        "metric_definitions": deepcopy(metrics), "metrics": summaries,
        "baseline_input": states[0], "variant_input": states[1],
        "omitted_metrics": missing, "elapsed_seconds": monotonic() - start,
        "limitations": [
            "Each parameter shares a uniform draw across A/B; distinct parameters are independent.",
            "Exceedance bounds use all completed pairs; null outcomes are unresolved.",
            f"p99 is sensitive to roughly {completed * .01:g} extreme observations or fewer.",
        ],
    }
