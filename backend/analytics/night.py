"""Compare closed-hour electricity with the same local slots before a report."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from statistics import median
from zoneinfo import ZoneInfo

from backend.analytics.model import HourlyObservation


VERSION = "closed-hour-median/1"
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
ZERO = Decimal(0)
USABLE_QUALITY = frozenset({"measured", "confirmed", "valid", "modeled", "synthetic_meter"})


@dataclass(frozen=True)
class NightDay:
    day: date
    status: str
    closed_hours: int | None = None
    quantity: Decimal | None = None
    expected_quantity: Decimal | None = None
    extra_quantity: Decimal | None = None
    relative_extra: Decimal | None = None
    extra_cost_rub: Decimal | None = None
    tariff_ids: tuple[str, ...] = ()
    quality: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class NightEpisode:
    office_id: str
    start: date
    end_exclusive: date
    status: str
    days: int
    quantity: Decimal
    expected_quantity: Decimal
    extra_quantity: Decimal
    extra_cost_rub: Decimal | None
    tariff_ids: tuple[str, ...]
    quality: tuple[str, ...]


def _dates(start: date, end: date):
    for offset in range((end - start).days):
        yield start + timedelta(days=offset)


def _nonnegative(value: Decimal | None) -> bool:
    return value is not None and value.is_finite() and value >= ZERO


def _verified_day(
    day: date, rows: list[HourlyObservation], zone: ZoneInfo,
) -> tuple[list[HourlyObservation] | None, tuple[str, ...]]:
    if not rows:
        return None, ("no_hourly_observations",)
    begin = datetime.combine(day, time.min, zone).astimezone(timezone.utc)
    end = datetime.combine(day + DAY, time.min, zone).astimezone(timezone.utc)
    duration, remainder = divmod(end - begin, HOUR)
    if duration < 1 or remainder:
        return None, ("unsupported_local_hour_alignment",)

    seen, closed, issues = set(), [], set()
    for row in rows:
        if row.start.utcoffset() is None or row.end.utcoffset() is None:
            issues.add("missing_time_offset")
            continue
        left, right = row.start.astimezone(timezone.utc), row.end.astimezone(timezone.utc)
        if not begin <= left < end or right > end or (left - begin) % HOUR or right - left != HOUR:
            issues.add("invalid_hour_interval")
            continue
        if left in seen:
            issues.add("duplicate_hour_interval")
        seen.add(left)
        if row.unit != "kWh":
            issues.add("incompatible_unit")
        if row.is_open is False:
            if not _nonnegative(row.quantity) or row.quality not in USABLE_QUALITY:
                issues.add("invalid_closed_hour_quantity")
            closed.append(row)
        elif row.is_open is not True:
            issues.add("unknown_operating_hours")
    if len(seen) != duration:
        issues.add("incomplete_hourly_coverage")
    return (None, tuple(sorted(issues))) if issues else (closed, ())


def _slot(row: HourlyObservation, zone: ZoneInfo) -> time:
    return row.start.astimezone(zone).time()


def _daily_result(day, closed, baselines, zone, relative_threshold, absolute_threshold):
    if not closed:
        return NightDay(day, "no_closed_hours", closed_hours=0)
    matches = [(row, baselines.get(_slot(row, zone))) for row in closed]
    quantity = sum((row.quantity for row, _ in matches), ZERO)
    quality = tuple(sorted({row.quality for row in closed}))
    if any(expected is None for _, expected in matches):
        return NightDay(
            day, "insufficient_history", closed_hours=len(closed), quantity=quantity,
            quality=quality, reasons=("comparable_closed_hours_missing",),
        )
    expected = sum((expected for _, expected in matches), ZERO)
    extra = max(quantity - expected, ZERO)
    relative = extra / expected if expected > ZERO else None
    elevated = (
        extra > ZERO and extra >= absolute_threshold
        and (relative is None or relative >= relative_threshold)
    )

    priced = [(row, row.quantity - amount) for row, amount in matches if row.quantity != amount]
    have_rates = all(_nonnegative(row.unit_rate) for row, _ in priced)
    if extra == ZERO:
        cost = ZERO
    elif have_rates:
        cost = max(sum((delta * row.unit_rate for row, delta in priced), ZERO), ZERO)
    else:
        cost = None
    return NightDay(
        day, "elevated" if elevated else "normal", len(closed), quantity, expected, extra, relative,
        cost, tuple(sorted({row.tariff_id for row, _ in priced if row.tariff_id is not None})),
        quality, ("missing_variable_tariff",) if cost is None else (),
    )


def _episodes(office_id: str, days: list[NightDay], consecutive_days: int) -> tuple[NightEpisode, ...]:
    episodes = []
    run = []
    for row in [*days, None]:
        if row is not None and row.status == "elevated":
            run.append(row)
            continue
        if len(run) >= consecutive_days:
            costs = [entry.extra_cost_rub for entry in run]
            if row is None:
                status = "active"
            elif row.status == "normal":
                status = "resolved"
            else:
                status = "ended_at_coverage_gap"
            episodes.append(NightEpisode(
                office_id, run[0].day, run[-1].day + DAY, status, len(run),
                sum((entry.quantity for entry in run), ZERO),
                sum((entry.expected_quantity for entry in run), ZERO),
                sum((entry.extra_quantity for entry in run), ZERO),
                sum(costs, ZERO) if all(cost is not None for cost in costs) else None,
                tuple(sorted({tariff for entry in run for tariff in entry.tariff_ids})),
                tuple(sorted({quality for entry in run for quality in entry.quality})),
            ))
        run = []
    return tuple(episodes)


def detect_night_overuse(
    observations: Iterable[HourlyObservation], *, office_id: str, timezone_name: str,
    start: date, end: date, min_history: int = 2, lookback_days: int = 42,
    relative_threshold: Decimal = Decimal("0.25"), absolute_threshold: Decimal = Decimal("0.10"),
    consecutive_days: int = 2,
) -> dict:
    """Use a frozen pre-period median per local closed hour, without look-ahead.

    A day must contain an unambiguous full hourly grid. Only closed intervals
    contribute to the baseline and comparison. Report-day gaps or missing
    historical slots prevent classifying that day, preserving honest coverage.
    """
    if end <= start:
        raise ValueError("end must be after start")
    if any(type(value) is not int or value < 1 for value in (min_history, lookback_days, consecutive_days)):
        raise ValueError("history, lookback and consecutive days must be positive integers")
    if not _nonnegative(relative_threshold) or not _nonnegative(absolute_threshold):
        raise ValueError("thresholds must be finite and nonnegative")
    zone = ZoneInfo(timezone_name)
    history_start = start - timedelta(days=min(lookback_days, (start - date.min).days))
    grouped = defaultdict(list)
    for row in observations:
        if row.office_id == office_id and history_start <= row.day < end:
            grouped[row.day].append(row)

    history = defaultdict(list)
    history_days = 0
    for day in sorted(key for key in grouped if key < start):
        closed, _ = _verified_day(day, grouped[day], zone)
        if not closed:
            continue
        history_days += 1
        slots = defaultdict(list)
        for row in closed:
            slots[_slot(row, zone)].append(row.quantity)
        for slot, values in slots.items():
            history[slot].append(median(values))
    baselines = {slot: median(values) for slot, values in history.items() if len(values) >= min_history}
    observed_days = sum(day >= start for day in grouped)
    days = []
    for day in _dates(start, end):
        closed, issues = _verified_day(day, grouped.get(day, []), zone)
        if closed is None:
            days.append(NightDay(day, "unavailable", reasons=issues))
        else:
            days.append(_daily_result(day, closed, baselines, zone, relative_threshold, absolute_threshold))

    comparable = sum(row.status in {"normal", "elevated"} for row in days)
    statuses = {row.status for row in days}
    reason = None
    if not observed_days:
        status, reason = "unavailable", "hourly_observations_required"
    elif comparable == len(days):
        status = "ok"
    elif comparable:
        status, reason = "partial", "some_days_are_not_comparable"
    elif "insufficient_history" in statuses:
        status, reason = "insufficient_history", "no_comparable_closed_hour_baseline"
    elif statuses == {"no_closed_hours"}:
        status, reason = "unavailable", "office_has_no_closed_hours"
    else:
        status, reason = "unavailable", "no_complete_hourly_days"
    return {
        "office_id": office_id, "timezone": timezone_name, "start": start, "end_exclusive": end,
        "resource": "electricity", "unit": "kWh", "currency": "RUB", "model_version": VERSION,
        "status": status, "reason": reason, "days": tuple(days),
        "episodes": _episodes(office_id, days, consecutive_days),
        "coverage": {"days_expected": len(days), "days_observed": observed_days,
                     "days_comparable": comparable, "history_days": history_days,
                     "baseline_hours": len(baselines)},
        "config": {"min_history": min_history, "lookback_days": lookback_days,
                   "relative_threshold": relative_threshold, "absolute_threshold": absolute_threshold,
                   "consecutive_days": consecutive_days},
        "limitations": ("Closed-hour comparison is a diagnostic signal; the cause requires verification.",),
    }


def night_episode_dates(report: dict) -> set[date]:
    return {day for episode in report["episodes"] for day in _dates(episode.start, episode.end_exclusive)}
