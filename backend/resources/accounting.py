"""Consumption and variable charges for cumulative meters."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("timestamps must have a UTC offset")
    return value.astimezone(timezone.utc)


def _duration(start: datetime, end: datetime) -> Decimal:
    elapsed = _utc(end) - _utc(start)
    return Decimal(elapsed // timedelta(microseconds=1))


def _nonnegative(value: Decimal, field: str) -> None:
    if not value.is_finite() or value < 0:
        raise ValueError(f"{field} must be finite and nonnegative")


@dataclass(frozen=True)
class Meter:
    id: str
    office_id: str
    resource: str
    unit: str
    installed_at: datetime
    removed_at: datetime | None = None
    multiplier: Decimal = Decimal(1)
    rollover_modulus: Decimal | None = None


@dataclass(frozen=True)
class Reading:
    meter_id: str
    measured_at: datetime
    value: Decimal
    unit: str
    rollover: bool = False


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime
    quantity: Decimal
    estimated: bool = False


@dataclass(frozen=True)
class Tariff:
    id: str
    start: datetime
    end: datetime
    rate: Decimal


@dataclass(frozen=True)
class Charge:
    interval: Interval
    tariff_id: str | None
    amount: Decimal | None


def validate_reading(meter: Meter, reading: Reading) -> None:
    if reading.meter_id != meter.id or reading.unit != meter.unit:
        raise ValueError("reading meter or unit does not match")
    _nonnegative(reading.value, "reading value")
    measured_at = _utc(reading.measured_at)
    if measured_at < _utc(meter.installed_at) or (
        meter.removed_at is not None and measured_at > _utc(meter.removed_at)
    ):
        raise ValueError("reading is outside the meter lifetime")
    if meter.rollover_modulus is not None and reading.value >= meter.rollover_modulus:
        raise ValueError("reading is outside the meter scale")


def consumption(
    meter: Meter, readings: list[Reading]
) -> tuple[list[Interval], list[str]]:
    """Return valid deltas within one meter lifetime and explain invalid pairs."""
    _nonnegative(meter.multiplier, "multiplier")
    if meter.multiplier == 0:
        raise ValueError("multiplier must be positive")
    if meter.rollover_modulus is not None:
        _nonnegative(meter.rollover_modulus, "rollover modulus")
        if meter.rollover_modulus == 0:
            raise ValueError("rollover modulus must be positive")
    groups = defaultdict(set)
    for reading in readings:
        validate_reading(meter, reading)
        groups[_utc(reading.measured_at)].add((reading.value, reading.rollover))

    intervals, issues = [], []
    previous = None
    continuous = False
    for end, values in sorted(groups.items()):
        if len(values) != 1:
            issues.append(f"{meter.id}: conflicting readings at {end.isoformat()}")
            continuous = False
            continue
        current, rollover = next(iter(values))
        if rollover and meter.rollover_modulus is None:
            issues.append(f"{meter.id}: rollover without scale at {end.isoformat()}")
            continuous = False
            continue
        if previous is not None:
            start, value = previous
            quantity = current - value
            if rollover:
                quantity += meter.rollover_modulus
            elif quantity < 0:
                issues.append(f"{meter.id}: negative delta at {end.isoformat()}")
                continuous = False
                continue
            if continuous:
                intervals.append(Interval(start, end, quantity * meter.multiplier))
        previous = end, current
        continuous = True
    return intervals, issues


def clip(interval: Interval, start: datetime, end: datetime) -> Interval | None:
    start = max(_utc(start), _utc(interval.start))
    end = min(_utc(end), _utc(interval.end))
    if start >= end:
        return None
    if start == interval.start and end == interval.end:
        return interval
    return Interval(
        start, end,
        interval.quantity * _duration(start, end) / _duration(interval.start, interval.end),
        estimated=True,
    )


def variable_charges(interval: Interval, tariffs: list[Tariff]) -> list[Charge]:
    """Apply one tariff series for the interval's resource, office and unit."""
    start, end = _utc(interval.start), _utc(interval.end)
    if start >= end:
        raise ValueError("consumption interval must have positive duration")
    _nonnegative(interval.quantity, "consumption")
    relevant = []
    for tariff in tariffs:
        left, right = _utc(tariff.start), _utc(tariff.end)
        if left >= right:
            raise ValueError(f"{tariff.id}: tariff interval must have positive duration")
        _nonnegative(tariff.rate, "tariff rate")
        if left < end and right > start:
            relevant.append((max(start, left), min(end, right), tariff))
    relevant.sort(key=lambda item: item[0])

    segments = []
    cursor = start
    for left, right, tariff in relevant:
        if left < cursor:
            raise ValueError(f"{tariff.id}: overlapping tariffs")
        if cursor < left:
            segments.append((cursor, left, None))
        segments.append((left, right, tariff))
        cursor = right
    if cursor < end:
        segments.append((cursor, end, None))

    charges = []
    allocated = Decimal(0)
    for left, right, tariff in segments:
        if right == end:
            quantity = interval.quantity - allocated
        else:
            quantity = interval.quantity * _duration(left, right) / _duration(start, end)
            allocated += quantity
        piece = Interval(left, right, quantity, interval.estimated or len(segments) > 1)
        charges.append(Charge(
            piece,
            tariff.id if tariff is not None else None,
            quantity * tariff.rate if tariff is not None else None,
        ))
    return charges


def rubles(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
