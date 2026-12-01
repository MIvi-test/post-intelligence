"""Preview a normalized CSV for cumulative and interval meters."""

import csv
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import StringIO
from typing import TextIO

from backend.resources.accounting import Meter, Reading, _utc, validate_reading
from backend.resources.imports import ImportIssue, preview_csv


FIELDS = ("meter_id", "measured_at", "value", "unit")


def _bounds(meter: Meter, reading: Reading, start: datetime) -> tuple[datetime, datetime]:
    validate_reading(meter, reading)
    left, right = _utc(start), _utc(reading.measured_at)
    if left >= right:
        raise ValueError("reading interval must have positive duration")
    if left < _utc(meter.installed_at):
        raise ValueError("reading interval starts outside the meter lifetime")
    if reading.rollover:
        raise ValueError("interval readings do not support rollover")
    return left, right


def _confirmed_intervals(interval_meters, existing):
    confirmed = defaultdict(dict)
    for reading, left in existing:
        meter = interval_meters[reading.meter_id]
        if left is None:
            raise ValueError("confirmed interval is missing its start")
        bounds = _bounds(meter, reading, left)
        saved = confirmed[reading.meter_id]
        if bounds in saved and saved[bounds] != reading.value:
            raise ValueError("conflicting confirmed intervals")
        saved[bounds] = reading.value
    for saved in confirmed.values():
        previous_end = None
        for left, right in sorted(saved):
            if previous_end is not None and left < previous_end:
                raise ValueError("overlapping confirmed intervals")
            previous_end = right
    return confirmed


def _interval_candidates(groups, confirmed):
    accepted, issues = [], []
    for meter_id, intervals in groups.items():
        saved = confirmed[meter_id]
        saved_bounds = sorted(saved)
        saved_starts = [left for left, _ in saved_bounds]
        candidates = []
        for bounds, entries in sorted(intervals.items()):
            first = entries[0][1]
            varied = any(reading.value != first.value for _, reading in entries)
            if varied or (bounds in saved and first.value != saved[bounds]):
                message = "conflicting interval readings"
            elif bounds in saved:
                issues.extend(ImportIssue(line, "duplicate reading", "warning") for line, _ in entries)
                continue
            else:
                left, right = bounds
                pos = bisect_left(saved_starts, right) - 1
                if pos < 0 or saved_bounds[pos][1] <= left:
                    candidates.append((left, right, entries))
                    continue
                message = "reading interval overlaps confirmed consumption"
            issues.extend(ImportIssue(line, message) for line, _ in entries)

        overlapping = set()
        furthest = None
        for index, (left, right, _) in enumerate(candidates):
            if furthest is not None and candidates[furthest][1] > left:
                overlapping.update((index, furthest))
            if furthest is None or right > candidates[furthest][1]:
                furthest = index
        for index, (left, _, entries) in enumerate(candidates):
            if index in overlapping:
                issues.extend(
                    ImportIssue(line, "reading interval overlaps another row in the batch")
                    for line, _ in entries
                )
            else:
                accepted.append((entries[0][1], left))
                issues.extend(ImportIssue(line, "duplicate reading", "warning") for line, _ in entries[1:])
    return accepted, issues


def preview_mixed_csv(
    source: TextIO,
    cumulative_meters: dict[str, Meter],
    interval_meters: dict[str, Meter],
    existing: list[tuple[Reading, datetime | None]],
    *,
    max_increase: Decimal | None = None,
) -> tuple[list[tuple[Reading, datetime | None]], list[ImportIssue]]:
    """Validate all rows and retain source line numbers for errors and warnings."""
    if cumulative_meters.keys() & interval_meters.keys():
        raise ValueError("a meter cannot belong to both import kinds")
    cumulative_existing, interval_existing = [], []
    for reading, left in existing:
        if reading.meter_id in cumulative_meters and left is None:
            cumulative_existing.append(reading)
        elif reading.meter_id in interval_meters:
            interval_existing.append((reading, left))
        else:
            raise ValueError("confirmed reading does not match an import meter")
    confirmed = _confirmed_intervals(interval_meters, interval_existing)

    reader = csv.DictReader(source, strict=True)
    headers = reader.fieldnames or []
    if not set(FIELDS).issubset(headers) or len(headers) != len(set(headers)):
        raise ValueError("CSV requires unique meter_id, measured_at, value and unit columns")
    cumulative_file = StringIO(newline="")
    writer = csv.writer(cumulative_file, lineterminator="\n")
    writer.writerow(FIELDS)
    cumulative_line = 1
    interval_rows = defaultdict(lambda: defaultdict(list))
    issues = []
    for row in reader:
        line = reader.line_num
        try:
            if None in row or any(row[field] is None for field in FIELDS):
                raise ValueError("unexpected number of columns")
            if row.get("format_error"):
                raise ValueError(row["format_error"])
            meter_id = row["meter_id"].strip()
            left_raw = (row.get("interval_start") or "").strip()
            if meter_id in cumulative_meters:
                if left_raw:
                    raise ValueError("cumulative reading cannot have interval_start")
                for field in FIELDS:
                    if "\r" in row[field] or "\n" in row[field]:
                        raise ValueError(f"{field}: multiline values are unsupported")
                cumulative_file.write("\n" * (line - cumulative_line - 1))
                writer.writerow(tuple(row[field] for field in FIELDS))
                cumulative_line = line
                continue

            meter = interval_meters.get(meter_id)
            if meter is None:
                raise ValueError("unknown meter_id")
            if not left_raw:
                raise ValueError("interval meter requires interval_start")
            reading = Reading(meter_id, _utc(datetime.fromisoformat(row["measured_at"].strip())),
                              Decimal(row["value"].strip()), row["unit"].strip())
            bounds = _bounds(meter, reading, datetime.fromisoformat(left_raw))
            interval_rows[meter_id][bounds].append((line, reading))
        except InvalidOperation:
            issues.append(ImportIssue(line, "invalid numeric value"))
        except (ValueError, OverflowError) as error:
            issues.append(ImportIssue(line, str(error)))

    cumulative_file.seek(0)
    cumulative, cumulative_issues = preview_csv(
        cumulative_file, cumulative_meters, cumulative_existing, max_increase=max_increase,
    )
    intervals, interval_issues = _interval_candidates(interval_rows, confirmed)
    accepted = [(reading, None) for reading in cumulative] + intervals
    return accepted, sorted(issues + cumulative_issues + interval_issues, key=lambda issue: issue.line)
