"""Daily coverage, resource intensity and comparisons for the analytics module."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import date
from decimal import Decimal, InvalidOperation

from backend.analytics.model import Observation, Office


QUALITY_MEASURED = {"actual", "confirmed", "measured", "synthetic_meter"}
QUALITY_ESTIMATED = {"estimated", "modeled", "modelled", "synthetic_estimation"}
QUALITY_REJECTED = {"invalid", "missing", "pending", "rejected", "unconfirmed", "unknown"}
INTENSITIES = ("per_square_meter", "per_visitor", "per_open_hour")
PEER_METHOD_VERSION = "peer-filters/1"


class IncompatibleUnits(ValueError):
    pass


def _office_index(offices: Mapping[str, Office] | Iterable[Office]) -> dict[str, Office]:
    entries = offices.values() if isinstance(offices, Mapping) else offices
    result = {}
    for office in entries:
        if office.id in result:
            raise ValueError(f"duplicate office: {office.id}")
        result[office.id] = office
    return result


def _scope(
    offices: Mapping[str, Office], applicable_office_ids: Iterable[str] | None,
) -> set[str]:
    scope = set(offices) if applicable_office_ids is None else set(applicable_office_ids)
    unknown = scope - offices.keys()
    if unknown:
        raise ValueError(f"unknown applicable offices: {', '.join(sorted(unknown))}")
    return scope


def _duration(start: date, end: date) -> int:
    days = (end - start).days
    if days <= 0:
        raise ValueError("period must have positive duration")
    return days


def _nonnegative(value: Decimal | int | None) -> bool:
    if value is None:
        return False
    if isinstance(value, Decimal) and not value.is_finite():
        return False
    return value >= 0


def _area(office: Office, resource: str) -> tuple[Decimal | None, bool]:
    if resource == "heat" and _nonnegative(office.heated_area_m2) and office.heated_area_m2 > 0:
        return office.heated_area_m2, False
    if _nonnegative(office.area_m2) and office.area_m2 > 0:
        return office.area_m2, resource == "heat"
    return None, False


def _ratio(numerator, denominator):
    return numerator / denominator if numerator is not None and denominator else None


def _quality_class(row: Observation) -> str:
    if row.quality in QUALITY_REJECTED or not _nonnegative(row.quantity):
        return "invalid_or_missing"
    if row.quality in QUALITY_MEASURED:
        return "measured"
    if row.quality in QUALITY_ESTIMATED:
        return "estimated"
    return "other"


def summarize(
    observations: Iterable[Observation],
    offices: Mapping[str, Office] | Iterable[Office],
    *,
    resource: str,
    start: date,
    end: date,
    applicable_office_ids: Iterable[str] | None = None,
) -> dict:
    """Aggregate one resource for local office-days in the half-open period.

    Report totals only when every applicable office-day is covered. Partial
    subtotals and coverage remain visible. Each intensity pairs quantity and
    denominator on the same office-days. Per-square-meter consumption uses
    area-days divided by the requested calendar duration.
    """
    days = _duration(start, end)
    index = _office_index(offices)
    scope = _scope(index, applicable_office_ids)
    selected = {}
    duplicates = set()
    for row in observations:
        if row.resource != resource or row.office_id not in scope or not start <= row.day < end:
            continue
        key = row.office_id, row.day
        if key in selected:
            duplicates.add(key)
        else:
            selected[key] = row

    quality = Counter()
    units = set()
    tariff_ids = set()
    numerator = defaultdict(Decimal)
    denominators = defaultdict(Decimal)
    matched = Counter()
    days_by_office = Counter()
    observed = Decimal(0)
    cost = Decimal(0)
    priced = 0
    fallback_area_days = 0
    for key, row in selected.items():
        if key in duplicates:
            continue
        quality_class = _quality_class(row)
        quality[quality_class] += 1
        if quality_class == "invalid_or_missing":
            continue
        if not row.unit:
            raise ValueError("observed quantity must have a unit")
        units.add(row.unit)
        days_by_office[row.office_id] += 1
        observed += row.quantity
        if _nonnegative(row.variable_cost):
            priced += 1
            cost += row.variable_cost
            if row.tariff_id:
                tariff_ids.add(row.tariff_id)

        area, fallback = _area(index[row.office_id], resource)
        fallback_area_days += fallback
        for metric, denominator in zip(INTENSITIES, (area, row.visitors, row.open_hours)):
            if _nonnegative(denominator):
                matched[metric] += 1
                numerator[metric] += row.quantity
                denominators[metric] += denominator

    if len(units) > 1:
        raise IncompatibleUnits(f"incompatible units for {resource}: {', '.join(sorted(units))}")

    expected = len(scope) * days
    observed_days = quality["measured"] + quality["estimated"] + quality["other"]
    area_days = denominators["per_square_meter"]
    denominators["per_square_meter"] /= days
    intensity = {
        metric: _ratio(numerator[metric], denominators[metric])
        for metric in INTENSITIES
    }
    return {
        "scope": {"office_ids": sorted(scope), "start": start, "end": end, "days": days},
        "resource": resource,
        "unit": next(iter(units), None),
        "quantity": observed if expected > 0 and observed_days == expected else None,
        "variable_cost": cost if expected > 0 and priced == expected else None,
        "observed_quantity": observed if observed_days else None,
        "observed_variable_cost": cost if priced else None,
        "tariff_ids": sorted(tariff_ids),
        "intensity": intensity,
        "intensity_denominators": dict(denominators),
        "coverage": {
            "expected_office_days": expected,
            "observed_office_days": observed_days,
            "priced_office_days": priced,
            "measured_office_days": quality["measured"],
            "estimated_office_days": quality["estimated"],
            "other_quality_office_days": quality["other"],
            "missing_office_days": expected - len(selected),
            "invalid_or_missing_observation_days": quality["invalid_or_missing"],
            "duplicate_office_days": len(duplicates),
            "incomplete_office_ids": sorted(key for key in scope if days_by_office[key] != days),
            "observed_fraction": Decimal(observed_days) / expected if expected else None,
            "priced_fraction": Decimal(priced) / expected if expected else None,
            "intensity_matched_office_days": {metric: matched[metric] for metric in INTENSITIES},
            "area_days_m2": area_days,
            "fallback_area_office_days": fallback_area_days,
        },
    }


def _difference(current, reference):
    absolute = None if current is None or reference is None else current - reference
    return {
        "current": current, "reference": reference, "absolute": absolute,
        "relative": _ratio(absolute, reference),
    }


def _complete_intensity(summary, metric):
    coverage = summary["coverage"]
    if coverage["intensity_matched_office_days"][metric] == coverage["expected_office_days"]:
        return summary["intensity"][metric]
    return None


def compare_periods(
    observations: Iterable[Observation],
    offices: Mapping[str, Office] | Iterable[Office],
    *,
    resource: str,
    start: date,
    end: date,
    reference_start: date,
    reference_end: date,
    applicable_office_ids: Iterable[str] | None = None,
    normalize_daily: bool = False,
) -> dict:
    """Compare the same office scope across periods of equal or normalized duration."""
    days = _duration(start, end)
    reference_days = _duration(reference_start, reference_end)
    if days != reference_days and not normalize_daily:
        raise ValueError("period durations differ; enable daily normalization")
    index = _office_index(offices)
    scope = _scope(index, applicable_office_ids)
    current_rows, reference_rows = [], []
    for row in observations:
        if row.office_id not in scope or row.resource != resource:
            continue
        if start <= row.day < end:
            current_rows.append(row)
        if reference_start <= row.day < reference_end:
            reference_rows.append(row)
    current = summarize(current_rows, index, resource=resource, start=start, end=end,
                        applicable_office_ids=scope)
    reference = summarize(reference_rows, index, resource=resource, start=reference_start,
                          end=reference_end, applicable_office_ids=scope)
    if current["unit"] and reference["unit"] and current["unit"] != reference["unit"]:
        raise IncompatibleUnits("period quantities use incompatible units")

    differences = {}
    for metric in ("quantity", "variable_cost", *INTENSITIES):
        if metric in INTENSITIES:
            left = _complete_intensity(current, metric)
            right = _complete_intensity(reference, metric)
        else:
            left, right = current[metric], reference[metric]
        if normalize_daily and metric not in ("per_visitor", "per_open_hour"):
            left = left / days if left is not None else None
            right = right / reference_days if right is not None else None
        differences[metric] = _difference(left, right)

    return {
        "current": current, "reference": reference,
        "daily_normalized": normalize_daily, "differences": differences,
    }


def _quantile(values: list[Decimal], probability: Decimal) -> Decimal:
    position = (len(values) - 1) * probability
    left = int(position)
    fraction = position - left
    if not fraction:
        return values[left]
    return values[left] + fraction * (values[left + 1] - values[left])


def _peer_exclusion(
    candidate: Office, target: Office, resource: str, area_tolerance: Decimal,
    *, same_kind: bool, same_heating: bool, same_climate: bool,
) -> str | None:
    if same_kind and (not candidate.kind or candidate.kind != target.kind):
        return "different_or_unknown_kind"
    if same_heating and (not candidate.heating or candidate.heating != target.heating):
        return "different_or_unknown_heating"
    if same_climate and (
        not candidate.climate_point_id or candidate.climate_point_id != target.climate_point_id
    ):
        return "different_or_unknown_climate"
    target_area, _ = _area(target, resource)
    area, _ = _area(candidate, resource)
    if target_area is None or area is None:
        return "unknown_area"
    if abs(area - target_area) > target_area * area_tolerance:
        return "outside_area_range"
    return None


def benchmark(
    observations: Iterable[Observation],
    offices: Mapping[str, Office] | Iterable[Office],
    *,
    office_id: str,
    resource: str,
    start: date,
    end: date,
    metric: str = "per_square_meter",
    applicable_office_ids: Iterable[str] | None = None,
    area_tolerance: Decimal = Decimal("0.30"),
    same_kind: bool = True,
    same_heating: bool = True,
    same_climate: bool = False,
    minimum_size: int = 5,
) -> dict:
    """Compare one office with an explicitly filtered cohort including the target."""
    _duration(start, end)
    if metric not in INTENSITIES:
        raise ValueError("unknown benchmarking metric")
    if type(minimum_size) is not int or minimum_size < 1:
        raise ValueError("minimum peer group size must be a positive integer")
    try:
        area_tolerance = Decimal(str(area_tolerance))
    except InvalidOperation as error:
        raise ValueError("area tolerance must be a number") from error
    if not _nonnegative(area_tolerance):
        raise ValueError("area tolerance must be finite and nonnegative")
    index = _office_index(offices)
    if office_id not in index:
        raise ValueError(f"unknown office: {office_id}")
    target = index[office_id]
    scope = _scope(index, applicable_office_ids)

    excluded = {}
    candidates = set()
    for candidate_id, candidate in index.items():
        if candidate_id not in scope:
            reason = "resource_not_applicable"
        else:
            reason = _peer_exclusion(
                candidate, target, resource, area_tolerance,
                same_kind=same_kind, same_heating=same_heating, same_climate=same_climate,
            )
        if reason is None:
            candidates.add(candidate_id)
        else:
            excluded[candidate_id] = reason

    grouped = defaultdict(list)
    for row in observations:
        if row.office_id in candidates and row.resource == resource and start <= row.day < end:
            grouped[row.office_id].append(row)

    values = {}
    units = {}
    for candidate_id in sorted(candidates):
        try:
            summary = summarize(
                grouped[candidate_id], {candidate_id: index[candidate_id]}, resource=resource,
                start=start, end=end,
            )
        except IncompatibleUnits:
            excluded[candidate_id] = "incompatible_unit"
            continue
        value = _complete_intensity(summary, metric)
        if value is None:
            excluded[candidate_id] = "incomplete_or_unavailable_intensity"
        else:
            units[candidate_id] = summary["unit"]
            values[candidate_id] = value

    target_unit = units.get(office_id)
    if target_unit:
        for candidate_id, unit in list(units.items()):
            if unit != target_unit:
                del values[candidate_id]
                excluded[candidate_id] = "incompatible_unit"
    else:
        for candidate_id in values:
            excluded[candidate_id] = "target_unit_unavailable"
        values.clear()

    target_value = values.get(office_id)
    status = (
        "target_unavailable" if target_value is None
        else "insufficient_group" if len(values) < minimum_size
        else "available"
    )
    result = {
        "method_version": PEER_METHOD_VERSION,
        "resource": resource,
        "unit": target_unit,
        "office_id": office_id,
        "start": start,
        "end": end,
        "metric": metric,
        "filters": {
            "same_kind": same_kind, "same_heating": same_heating, "same_climate": same_climate,
            "area_tolerance": area_tolerance,
        },
        "minimum_size": minimum_size,
        "size": len(values),
        "included_office_ids": sorted(values),
        "excluded": dict(sorted(excluded.items())),
        "status": status,
        "target": target_value,
        "median": None,
        "q1": None,
        "q3": None,
        "iqr": None,
        "percentile": None,
        "relative_deviation": None,
    }
    if status != "available":
        return result

    ordered = sorted(values.values())
    q1 = _quantile(ordered, Decimal("0.25"))
    median = _quantile(ordered, Decimal("0.5"))
    q3 = _quantile(ordered, Decimal("0.75"))
    below = sum(value < target_value for value in ordered)
    equal = sum(value == target_value for value in ordered)
    percentile = Decimal(100) * (Decimal(below) + Decimal(equal) / 2) / len(ordered)
    result.update(median=median, q1=q1, q3=q3, iqr=q3 - q1, percentile=percentile,
                  relative_deviation=_ratio(target_value - median, median))
    return result
