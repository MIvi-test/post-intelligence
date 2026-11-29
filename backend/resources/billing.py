"""Interval-meter normalization and versioned variable tariffs."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from itertools import pairwise

from backend.resources.accounting import Interval, Meter, Tariff, _nonnegative, _utc, clip, variable_charges


@dataclass(frozen=True)
class IntervalReading:
    """Counter increment supplied for a known half-open interval."""

    meter_id: str
    start: datetime
    end: datetime
    value: Decimal
    unit: str


def interval_consumption(
    meter: Meter,
    readings: Iterable[IntervalReading],
    *,
    start: datetime | None = None,
    end: datetime | None = None,
) -> tuple[list[Interval], list[str]]:
    """Normalize interval readings and report gaps in the requested meter lifetime.

    Overlaps and invalid readings require correction before the series can be used.
    Exact duplicates are counted once. If no window is supplied, only the gaps
    between the first and last readings can be inferred.
    """
    _nonnegative(meter.multiplier, "multiplier")
    if meter.multiplier == 0:
        raise ValueError("multiplier must be positive")
    installed = _utc(meter.installed_at)
    removed = _utc(meter.removed_at) if meter.removed_at is not None else None
    if removed is not None and installed >= removed:
        raise ValueError("meter lifetime must have positive duration")
    if (start is None) != (end is None):
        raise ValueError("both interval bounds are required")
    if start is not None and end is not None:
        start, end = _utc(start), _utc(end)
        if start >= end:
            raise ValueError("report interval must have positive duration")
        start = max(start, installed)
        if removed is not None:
            end = min(end, removed)

    quantities = {}
    for reading in readings:
        if reading.meter_id != meter.id or reading.unit != meter.unit:
            raise ValueError("reading meter or unit does not match")
        _nonnegative(reading.value, "reading value")
        left, right = _utc(reading.start), _utc(reading.end)
        if left >= right:
            raise ValueError("reading interval must have positive duration")
        if left < installed or (removed is not None and right > removed):
            raise ValueError("reading is outside the meter lifetime")
        bounds = left, right
        if bounds in quantities and quantities[bounds] != reading.value:
            raise ValueError(f"{meter.id}: conflicting interval readings at {left.isoformat()}")
        quantities[bounds] = reading.value

    intervals = []
    issues = []
    previous_end = None
    cursor = start
    for (left, right), value in sorted(quantities.items()):
        if previous_end is not None and left < previous_end:
            raise ValueError(f"{meter.id}: overlapping interval readings at {left.isoformat()}")
        previous_end = right
        interval = Interval(left, right, value * meter.multiplier)
        if start is not None and end is not None:
            interval = clip(interval, start, end)
            if interval is None:
                continue
        if cursor is not None and interval.start > cursor:
            issues.append(_gap(meter.id, cursor, interval.start))
        cursor = interval.end
        intervals.append(interval)
    if cursor is not None and end is not None and cursor < end:
        issues.append(_gap(meter.id, cursor, end))
    return intervals, issues


def _gap(meter_id: str, start: datetime, end: datetime) -> str:
    return f"{meter_id}: missing readings for [{start.isoformat()}, {end.isoformat()})"


@dataclass(frozen=True)
class TariffVersion:
    """Variable RUB rate at a particular revision of a tariff.

    Regions, offices and categories use identifiers supplied by the caller.
    A band labels zonal consumption already classified by the meter or caller.
    The amount retains its tariff's tax basis.
    """

    id: str
    version: int
    start: datetime
    end: datetime
    rate: Decimal
    resource: str
    unit: str
    region_id: str | None = None
    office_id: str | None = None
    category: str | None = None
    band: str | None = None
    vat_included: bool | None = None
    source: str = "manual"


@dataclass(frozen=True)
class VersionedCharge:
    interval: Interval
    tariff: TariffVersion | None
    amount: Decimal | None


def _latest_tariffs(tariffs: Iterable[TariffVersion]) -> dict[str, TariffVersion]:
    versions = {}
    latest = {}
    for tariff in tariffs:
        if type(tariff.version) is not int or tariff.version < 1:
            raise ValueError(f"{tariff.id}: tariff version must be a positive integer")
        key = tariff.id, tariff.version
        if key in versions and tariff != versions[key]:
            raise ValueError(f"{tariff.id}: conflicting records for tariff version {tariff.version}")
        versions[key] = tariff
        if tariff.id not in latest or latest[tariff.id].version < tariff.version:
            latest[tariff.id] = tariff
    return latest


def _priority(tariff: TariffVersion) -> tuple[int, bool, bool]:
    scope = 2 if tariff.office_id is not None else int(tariff.region_id is not None)
    return scope, tariff.category is not None, tariff.band is not None


def tariff_charges(
    interval: Interval,
    tariffs: Iterable[TariffVersion],
    *,
    resource: str,
    unit: str,
    office_id: str | None = None,
    region_id: str | None = None,
    category: str | None = None,
    band: str | None = None,
) -> list[VersionedCharge]:
    """Price one consumption interval with matched tariff version metadata.

    Office rates override region rates, which override common rates. Within the
    same scope a named category overrides an unspecified one, then an exact
    band can override a flat rate. A zonal winner with no known band leaves the
    amount unknown. Give the function only the versions in the requested
    snapshot for historical calculation.
    """
    start, end = _utc(interval.start), _utc(interval.end)
    latest = _latest_tariffs(tariffs)
    tracks = defaultdict(list)
    for tariff in latest.values():
        if (
            tariff.resource != resource
            or tariff.unit != unit
            or (tariff.office_id is not None and tariff.office_id != office_id)
            or (tariff.region_id is not None and tariff.region_id != region_id)
            or (tariff.category is not None and tariff.category != category)
            or (band is not None and tariff.band is not None and tariff.band != band)
        ):
            continue
        left, right = _utc(tariff.start), _utc(tariff.end)
        if left >= right:
            raise ValueError(f"{tariff.id}: tariff interval must have positive duration")
        _nonnegative(tariff.rate, "tariff rate")
        if left < end and right > start:
            tracks[(_priority(tariff), tariff.band)].append(
                (max(start, left), min(end, right), tariff)
            )

    boundaries = {start, end}
    candidates = []
    for track in tracks.values():
        track.sort(key=lambda item: item[0])
        previous_end = None
        for left, right, tariff in track:
            if previous_end is not None and left < previous_end:
                raise ValueError(f"{tariff.id}: overlapping tariffs in the same scope")
            previous_end = right
            boundaries.update((left, right))
            candidates.append((left, right, tariff))

    segments = []
    for left, right in pairwise(sorted(boundaries)):
        active = (row for a, b, row in candidates if a <= left and right <= b)
        chosen = max(active, key=_priority, default=None)
        if chosen is None or (band is None and chosen.band is not None):
            continue
        if segments and segments[-1].id == chosen.id and segments[-1].end == left:
            prior = segments.pop()
            left = prior.start
        segments.append(Tariff(chosen.id, left, right, chosen.rate))

    return [
        VersionedCharge(piece.interval, latest.get(piece.tariff_id), piece.amount)
        for piece in variable_charges(interval, segments)
    ]
