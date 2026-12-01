"""Weather-adjusted daily baselines and potential overconsumption episodes."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from backend.analytics.model import Observation


MODEL_VERSION = "daily-ridge-4"
_ZERO = Decimal(0)
_DAY = timedelta(days=1)
_FEATURES = ("open_hours", "visitors", "hdd", "cdd")
_HEATING = {"heat_16": 16, "heat_12": 12, "heat_4": 4, "heat_minus_8": -8}
_COOLING = {"cool_21": 21, "cool_24": 24, "cool_27": 27, "cool_30": 30}
_ELECTRIC_FEATURES = ("open_hours", "visitors", "hdd", *_HEATING, *_COOLING)
_ACCEPTED_QUALITY = {"measured", "confirmed", "valid", "modeled", "modelled", "synthetic_meter"}


@dataclass(frozen=True)
class AnomalyPolicy:
    relative_threshold: Decimal = Decimal("0.25")
    absolute_threshold: Decimal | None = Decimal("0.10")
    cost_threshold: Decimal | None = None
    consecutive_days: int = 3
    min_history: int = 30
    max_history_days: int = 730

    def __post_init__(self):
        thresholds = (self.relative_threshold, self.absolute_threshold, self.cost_threshold)
        if self.relative_threshold is None or any(
            value is not None and (type(value) not in (Decimal, int) or not Decimal(value).is_finite() or value < 0)
            for value in thresholds
        ):
            raise ValueError("anomaly thresholds must be finite and nonnegative")
        if self.absolute_threshold is None and self.cost_threshold is None:
            raise ValueError("an absolute quantity or cost threshold is required")
        if type(self.consecutive_days) is not int or self.consecutive_days < 1:
            raise ValueError("consecutive_days must be a positive integer")
        if type(self.min_history) is not int or self.min_history < 10:
            raise ValueError("min_history must be an integer of at least 10")
        if type(self.max_history_days) is not int or self.max_history_days < self.min_history:
            raise ValueError("max_history_days must be at least min_history")


@dataclass(frozen=True)
class ResourceAnomalyPolicy(AnomalyPolicy):
    spike_threshold: Decimal = Decimal("0.40")
    drift_threshold: Decimal = Decimal("0.06")
    drift_absolute_threshold: Decimal = Decimal("0.02")
    drift_days: int = 7
    chronic_threshold: Decimal = Decimal("0.25")
    chronic_days: int = 21

    def __post_init__(self):
        super().__post_init__()
        if not all(value.is_finite() and value > 0 for value in (
            self.spike_threshold, self.drift_threshold, self.drift_absolute_threshold, self.chronic_threshold
        )):
            raise ValueError("resource thresholds must be finite and positive")
        if min(self.drift_days, self.chronic_days) < 2:
            raise ValueError("persistence requires at least two days")


def resource_anomaly_policy(resource: str) -> ResourceAnomalyPolicy:
    sustained, spike, drift, absolute, drift_absolute = {
        "electricity": ("0.16", "0.35", "0.045", "1.0", "0.30"),
        "water": ("0.14", "0.30", "0.035", "0.06", "0.015"),
        "sewer": ("0.14", "0.30", "0.035", "0.06", "0.015"),
        "heat": ("0.18", "0.40", "0.06", "0.005", "0.001"),
        "gas": ("0.18", "0.40", "0.06", "0.50", "0.15"),
    }.get(resource, ("0.25", "0.45", "0.08", "0.10", "0.02"))
    return ResourceAnomalyPolicy(relative_threshold=Decimal(sustained),
                                 spike_threshold=Decimal(spike), drift_threshold=Decimal(drift),
                                 absolute_threshold=Decimal(absolute),
                                 drift_absolute_threshold=Decimal(drift_absolute))


def _runs(days, condition):
    pending = []
    for day in days:
        if condition(day):
            pending.append(day)
        elif pending:
            yield pending
            pending = []
    if pending:
        yield pending


def _resource_episodes(days, scope, end, policy, validation, peer_expectations, night_dates):
    """Allocate each day once, with episode evidence taking precedence."""
    confirmed = {}
    residual_limit = validation["upper_residual_p90"] or _ZERO
    robust_limit = validation["upper_residual_robust"] or _ZERO
    for run in _runs(days, lambda day: day["threshold_exceeded"]):
        if len(run) >= policy.consecutive_days:
            confirmed.update((day["day"], "sustained") for day in run)
    for day in days:
        if day["confidence"] != "validated_historical" or day["relative"] is None:
            continue
        if day["excess"] <= robust_limit or not _is_significant(
            day["excess"], day["positive_residual_cost_rub"], policy
        ):
            continue
        if day["day"] in night_dates:
            confirmed[day["day"]] = "night_load"
        elif day["relative"] >= policy.spike_threshold:
            confirmed[day["day"]] = "spike"

    reports = {"detected": [], "potential": [], "chronic": []}
    for run in _runs(days, lambda day: day["day"] in confirmed):
        episode = _episode(run, scope, end)
        episode["evidence"] = sorted({confirmed[day["day"]] for day in run})
        reports["detected"].append(episode)

    drift_dates = set()
    for run in _runs(days, lambda day: day["confidence"] == "validated_historical"
                     and day["relative"] is not None and day["relative"] > 0
                     and day["excess"] >= policy.drift_absolute_threshold
                     and day["day"] not in confirmed):
        ewma = cusum = _ZERO
        for day in run:
            relative = day["relative"]
            threshold = max(policy.drift_threshold, residual_limit / day["expected"])
            ewma += Decimal("0.25") * (relative - ewma)
            cusum = max(_ZERO, cusum + relative - threshold / 2)
            if ewma >= threshold and cusum >= threshold * policy.drift_days / 2:
                drift_dates.update(item["day"] for item in run)
                break
    for run in _runs(days, lambda day: day["day"] in drift_dates):
        if len(run) >= policy.drift_days:
            reports["potential"].append({**_episode(run, scope, end), "evidence": ["ewma_cusum"]})
        else:
            drift_dates.difference_update(day["day"] for day in run)

    peer_days = []
    for day in days:
        expected = peer_expectations.get(day["day"])
        if (day["day"] in confirmed or day["day"] in drift_dates or day["observed"] is None
                or not _nonnegative(expected) or expected == 0):
            peer_days.append(None)
            continue
        excess = day["observed"] - expected
        if excess / expected < policy.chronic_threshold:
            peer_days.append(None)
            continue
        cost = excess * day["unit_rate"] if day["unit_rate"] is not None else None
        peer_days.append({**day, "expected": expected, "excess": excess, "positive_residual_cost_rub": cost})
    for run in _runs(peer_days, bool):
        if len(run) >= policy.chronic_days:
            reports["chronic"].append({**_episode(run, scope, end), "evidence": ["comparable_peers"]})
    return reports


@dataclass(frozen=True)
class _Baseline:
    fields: tuple[str, ...]
    means: tuple[Decimal, ...]
    scales: tuple[Decimal, ...]
    weights: tuple[Decimal, ...]
    mean_quantity: Decimal

    def predict(self, row: Observation) -> Decimal | None:
        features = _feature_values(row, self.fields)
        if features is None:
            return None
        adjustment = sum(
            (value - mean) / scale * weight
            for value, mean, scale, weight in zip(features, self.means, self.scales, self.weights)
        )
        return max(_ZERO, self.mean_quantity + adjustment)

    def coefficients(self) -> dict:
        slopes = tuple(weight / scale for weight, scale in zip(self.weights, self.scales))
        intercept = self.mean_quantity - sum(slope * mean for slope, mean in zip(slopes, self.means))
        return {"intercept": intercept, **dict(zip(self.fields, slopes))}


def _nonnegative(value) -> bool:
    return value is not None and Decimal(value).is_finite() and value >= 0


def _usable(row: Observation) -> bool:
    return row.quality in _ACCEPTED_QUALITY and _nonnegative(row.quantity)


def _feature_values(row: Observation, fields: tuple[str, ...]) -> tuple[Decimal, ...] | None:
    values = []
    for name in fields:
        if name in _HEATING or name in _COOLING:
            temperature = row.temperature_c
            if temperature is None or not Decimal(temperature).is_finite():
                return None
            if name in _HEATING:
                values.append(max(_ZERO, _HEATING[name] - temperature))
            elif _nonnegative(row.open_hours):
                values.append(max(_ZERO, temperature - _COOLING[name]) * row.open_hours)
            else:
                return None
        else:
            values.append(getattr(row, name))
    if any(not _nonnegative(value) for value in values):
        return None
    return tuple(Decimal(value) for value in values)


def _mean(values) -> Decimal:
    values = tuple(values)
    return sum(values, _ZERO) / len(values)


def _solve(matrix: list[list[Decimal]], target: list[Decimal]) -> tuple[Decimal, ...]:
    """Solve the small standardized, regularized normal system."""
    size = len(target)
    rows = [[*columns, value] for columns, value in zip(matrix, target)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda row: abs(rows[row][col]))
        rows[col], rows[pivot] = rows[pivot], rows[col]
        divisor = rows[col][col]
        rows[col] = [value / divisor for value in rows[col]]
        for row in range(col + 1, size):
            multiplier = rows[row][col]
            rows[row] = [value - multiplier * reference for value, reference in zip(rows[row], rows[col])]
    solution = [_ZERO] * size
    for row in range(size - 1, -1, -1):
        solution[row] = rows[row][-1] - sum(rows[row][col] * solution[col] for col in range(row + 1, size))
    return tuple(solution)


def _fit(rows: list[Observation], fields: tuple[str, ...]) -> _Baseline:
    measurements = [row.quantity for row in rows]
    raw_features = [_feature_values(row, fields) for row in rows]
    means = tuple(_mean(column) for column in zip(*raw_features))
    scales = tuple(
        _mean((value - mean) ** 2 for value in column).sqrt() or Decimal(1)
        for column, mean in zip(zip(*raw_features), means)
    )
    features = [
        tuple((value - mean) / scale for value, mean, scale in zip(row, means, scales))
        for row in raw_features
    ]
    mean_quantity = _mean(measurements)
    columns = tuple(zip(*features))
    penalty = Decimal("0.000001")
    left = [
        [_mean(a * b for a, b in zip(first, second)) + (penalty if i == j else _ZERO)
         for j, second in enumerate(columns)]
        for i, first in enumerate(columns)
    ]
    right = [_mean(value * (actual - mean_quantity) for value, actual in zip(column, measurements))
             for column in columns]
    return _Baseline(fields, means, scales, _solve(left, right), mean_quantity)


def _validate(model: _Baseline, rows: list[Observation]) -> dict:
    if not rows:
        return {"count": 0, "start": None, "end": None, "mae": None, "bias_actual_minus_expected": None,
                "upper_residual_p90": None, "upper_residual_robust": None}
    residuals = sorted(row.quantity - model.predict(row) for row in rows)
    upper = max(_ZERO, residuals[(9 * len(residuals) + 9) // 10 - 1])
    center = median(residuals)
    spread = median(abs(residual - center) for residual in residuals)
    return {"count": len(rows), "start": rows[0].day, "end": rows[-1].day + _DAY,
            "mae": _mean(abs(residual) for residual in residuals),
            "bias_actual_minus_expected": _mean(residuals), "upper_residual_p90": upper,
            "upper_residual_robust": max(_ZERO, center + 4 * spread)}


def _fallback(row: Observation, history: list[Observation], fields: tuple[str, ...]) -> Decimal | None:
    candidates = [old for old in history if old.day.weekday() == row.day.weekday()]
    if _nonnegative(row.open_hours):
        candidates = [old for old in candidates if _nonnegative(old.open_hours)
                      and bool(old.open_hours) == bool(row.open_hours)]
    if len(candidates) < 3:
        return None
    factors = {"open_hours": Decimal(2), "visitors": Decimal(50), "hdd": Decimal(4), "cdd": Decimal(4)}
    active_fields = [field for field in fields if _nonnegative(getattr(row, field))]

    def distance(old):
        return sum(
            abs(Decimal(getattr(row, field)) - Decimal(getattr(old, field))) / factors[field]
            if _nonnegative(getattr(old, field)) else Decimal(100)
            for field in active_fields
        ), -old.day.toordinal()

    nearest = sorted(candidates, key=distance)[:9]
    return median(item.quantity for item in nearest)


def _is_significant(excess: Decimal, cost: Decimal | None, policy: AnomalyPolicy) -> bool:
    return (policy.absolute_threshold is not None and excess >= policy.absolute_threshold) or (
        policy.cost_threshold is not None and cost is not None and cost >= policy.cost_threshold
    )


def _episode(rows: list[dict], scope: tuple[str, str, str], report_end: date) -> dict:
    office, resource, unit = scope
    start = rows[0]["day"]
    end = rows[-1]["day"] + _DAY
    amounts = [row["positive_residual_cost_rub"] for row in rows]
    checks = ["Подтвердить показания и проверить замены приборов",
              "Уточнить изменения графика, посещаемости и состава оборудования"]
    if resource in ("water", "sewer"):
        checks.append("Проверить ночной расход воды по частым измерениям")
    elif resource == "electricity":
        checks.append("Сверить интервальный профиль с графиком и режимами оборудования")
    else:
        checks.append("Сопоставить показания с погодой и проверить режим отопления")
    return {
        "id": f"{office}/{resource}/{unit}/{start.isoformat()}", "start": start, "end": end,
        "active": end == report_end, "count": len(rows),
        "observed": sum(row["observed"] for row in rows), "expected": sum(row["expected"] for row in rows),
        "excess": sum(row["excess"] for row in rows),
        "estimated_cost_rub": None if any(amount is None for amount in amounts) else sum(amounts),
        "tariff_ids": sorted({row["tariff_id"] for row in rows if row["tariff_id"] is not None}),
        "checks": checks,
    }


def analyze_anomalies(
    rows: Iterable[Observation], start: date, end: date, *, policy: AnomalyPolicy = AnomalyPolicy(),
    excluded_training_dates: Iterable[date] = (), peer_expectations: Mapping[date, Decimal] | None = None,
    night_evidence_dates: Iterable[date] = (),
) -> dict:
    """Score one office/resource/unit daily series over a half-open interval."""
    if start >= end:
        raise ValueError("anomaly period must have positive duration")
    history_start = date.fromordinal(max(1, start.toordinal() - policy.max_history_days))
    by_day: dict[date, list[Observation]] = defaultdict(list)
    scopes = set()
    for row in rows:
        if history_start <= row.day < end:
            scopes.add((row.office_id, row.resource, row.unit))
            by_day[row.day].append(row)
    if len(scopes) > 1:
        raise ValueError("anomaly analysis requires one office, resource and unit")
    scope = next(iter(scopes), (None, None, None))
    fields = _FEATURES[:2] if scope[1] in ("water", "sewer") else _FEATURES
    exclusions = set(excluded_training_dates)
    historical = [items[0] for day, items in sorted(by_day.items())
                  if day < start and day not in exclusions and len(items) == 1 and _usable(items[0])]
    complete = [row for row in historical if _feature_values(row, fields) is not None]
    if scope[1] == "electricity":
        weather_complete = [row for row in historical if _feature_values(row, _ELECTRIC_FEATURES) is not None]
        cold_days = sum(row.temperature_c <= 16 for row in weather_complete)
        warm_open_days = sum(row.temperature_c >= 21 and row.open_hours > 0 for row in weather_complete)
        if len(weather_complete) >= policy.min_history and cold_days >= 10 and warm_open_days >= 10:
            fields, complete = _ELECTRIC_FEATURES, weather_complete
    model = None
    validation = _validate(None, [])
    training_rows = []
    if len(complete) >= policy.min_history:
        holdout = max(5, len(complete) // 5)
        training_rows = complete[:-holdout]
        model = _fit(training_rows, fields)
        validation = _validate(model, complete[-holdout:])

    days, warnings, episodes, pending = [], [], [], []
    warm_residuals = []
    for offset in range((end - start).days):
        day = start + timedelta(days=offset)
        records = by_day.get(day, ())
        expected = observed = relative = excess = cost = None
        method = None
        row = records[0] if len(records) == 1 else None
        if row is None:
            code = "missing_day" if not records else "duplicate_day"
            warnings.append({"day": day, "code": code, "quality": None})
        elif not _usable(row):
            warnings.append({"day": day, "code": "invalid_or_untrusted_observation", "quality": row.quality})
        if row is not None:
            if model is not None:
                expected = model.predict(row)
                if expected is not None:
                    method = "weather_adjusted" if "hdd" in fields else "activity_adjusted"
            if expected is None:
                expected = _fallback(row, historical, _FEATURES if fields == _ELECTRIC_FEATURES else fields)
                if expected is not None:
                    method = "comparable_day_median"
            if _usable(row):
                observed = row.quantity
        rate = row.unit_rate if row is not None and row.tariff_id and _nonnegative(row.unit_rate) else None
        if observed is not None and expected is not None:
            excess = observed - expected
            relative = excess / expected if expected > 0 else None
            if rate is not None:
                cost = max(_ZERO, excess) * rate
        scored = {
            "day": day, "observed": observed, "expected": expected, "excess": excess, "relative": relative,
            "positive_residual_cost_rub": cost, "baseline_method": method,
            "unit_rate": rate,
            "tariff_id": row.tariff_id if row is not None else None,
            "quality": row.quality if row is not None else None,
            "confidence": (("validated_historical" if method != "comparable_day_median" else "low")
                           if method is not None else None),
        }
        candidate = (method in ("weather_adjusted", "activity_adjusted")
                     and relative is not None and relative >= policy.relative_threshold
                     and excess > validation["upper_residual_p90"] and _is_significant(excess, cost, policy))
        if (scope[1] == "electricity" and method == "weather_adjusted" and observed is not None
                and expected is not None and row.temperature_c is not None
                and Decimal(row.temperature_c).is_finite() and row.temperature_c >= 21 and _nonnegative(row.open_hours) and row.open_hours > 0):
            warm_residuals.append((observed, expected))
        scored["threshold_exceeded"] = candidate
        days.append(scored)
        if candidate:
            pending.append(scored)
        else:
            if len(pending) >= policy.consecutive_days:
                episodes.append(_episode(pending, scope, end))
            pending = []
    if len(pending) >= policy.consecutive_days:
        episodes.append(_episode(pending, scope, end))

    loss_categories = (
        _resource_episodes(days, scope, end, policy, validation, peer_expectations or {},
                           set(night_evidence_dates))
        if isinstance(policy, ResourceAnomalyPolicy) else {"detected": episodes, "potential": [], "chronic": []}
    )
    return {
        "loss_categories": loss_categories,
        "model_version": MODEL_VERSION, "office_id": scope[0], "resource": scope[1], "unit": scope[2],
        "status": ("available" if model is not None else
                   "low_confidence" if any(day["expected"] is not None for day in days) else "unavailable"),
        "policy": asdict(policy),
        "period": {"start": start, "end": end},
        "training": {
            "available_count": len(historical), "count": len(training_rows),
            "start": training_rows[0].day if training_rows else None,
            "end": training_rows[-1].day + _DAY if training_rows else None,
            "basis": "temperature_segments" if fields == _ELECTRIC_FEATURES else "degree_days" if "hdd" in fields else "activity",
            "coefficients": model.coefficients() if model is not None else None,
        },
        "validation": validation, "days": days, "warnings": warnings, "episodes": loss_categories["detected"],
        "warm_open_day_diagnostic": ({
            "count": len(warm_residuals),
            "observed": sum((actual for actual, _ in warm_residuals), _ZERO),
            "expected": sum((expected for _, expected in warm_residuals), _ZERO),
            "relative_residual": (sum((actual - expected for actual, expected in warm_residuals), _ZERO)
                                  / sum((expected for _, expected in warm_residuals), _ZERO)
                                  if sum((expected for _, expected in warm_residuals), _ZERO) > 0 else None),
            "interpretation": "descriptive_only_not_an_alert_or_cause",
        } if scope[1] == "electricity" else None),
    }
