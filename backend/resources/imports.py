"""Preview normalized meter CSV before application-level confirmation."""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import TextIO

from backend.resources.accounting import Meter, Reading, validate_reading


@dataclass(frozen=True)
class ImportIssue:
    line: int
    message: str
    severity: str = "error"


def preview_csv(
    source: TextIO,
    meters: dict[str, Meter],
    existing: list[Reading],
    *, max_increase: Decimal | None = None,
) -> tuple[list[Reading], list[ImportIssue]]:
    if max_increase is not None and (not max_increase.is_finite() or max_increase < 0):
        raise ValueError("maximum increase must be finite and nonnegative")
    reader = csv.DictReader(source, strict=True)
    required = {"meter_id", "measured_at", "value", "unit"}
    headers = reader.fieldnames or []
    if not required.issubset(headers) or len(headers) != len(set(headers)):
        raise ValueError("CSV requires unique meter_id, measured_at, value and unit columns")

    saved = {}
    for reading in existing:
        if reading.meter_id not in meters:
            raise ValueError("confirmed reading has an unknown meter")
        validate_reading(meters[reading.meter_id], reading)
        key = reading.meter_id, reading.measured_at.astimezone(timezone.utc)
        previous = saved.get(key)
        if previous is not None and (previous.value, previous.rollover) != (
            reading.value, reading.rollover
        ):
            raise ValueError("conflicting confirmed readings")
        saved[key] = reading
    pending = defaultdict(list)
    issues = []
    for row in reader:
        line = reader.line_num
        try:
            if None in row or any(row[field] is None for field in required):
                raise ValueError("unexpected number of columns")
            if row.get("format_error"):
                raise ValueError(row["format_error"])
            meter_id = row["meter_id"].strip()
            if meter_id not in meters:
                raise ValueError("unknown meter_id")
            reading = Reading(
                meter_id,
                datetime.fromisoformat(row["measured_at"].strip()),
                Decimal(row["value"].strip()),
                row["unit"].strip(),
            )
            validate_reading(meters[meter_id], reading)
            reading = Reading(
                meter_id, reading.measured_at.astimezone(timezone.utc), reading.value, reading.unit
            )
        except (ValueError, InvalidOperation) as error:
            message = str(error) if isinstance(error, ValueError) else "invalid numeric value"
            issues.append(ImportIssue(line, message))
            continue
        pending[(meter_id, reading.measured_at)].append((line, reading))

    candidates_by_meter = defaultdict(dict)
    for key, candidates in pending.items():
        first = candidates[0][1]
        previous = saved.get(key)
        if any(reading.value != first.value for _, reading in candidates) or (
            previous is not None and previous.value != first.value
        ):
            issues.extend(ImportIssue(line, "conflicting readings") for line, _ in candidates)
            continue
        if previous is None:
            candidates_by_meter[first.meter_id][first.measured_at] = candidates[0]
            candidates = candidates[1:]
        issues.extend(ImportIssue(line, "duplicate reading", "warning") for line, _ in candidates)
    saved_by_meter = defaultdict(dict)
    for (meter_id, instant), reading in saved.items():
        saved_by_meter[meter_id][instant] = reading
    accepted = []
    for meter_id, pending_rows in candidates_by_meter.items():
        confirmed = saved_by_meter[meter_id]
        timeline = sorted(confirmed.keys() | pending_rows.keys())
        next_confirmed = {}
        following = None
        for instant in reversed(timeline):
            if instant in confirmed:
                following = confirmed[instant]
            else:
                next_confirmed[instant] = following

        previous = None
        for instant in timeline:
            if instant in confirmed:
                previous = confirmed[instant]
                continue
            line, reading = pending_rows[instant]
            following = next_confirmed[instant]
            if (previous is not None and reading.value < previous.value) or (
                following is not None and not following.rollover and reading.value > following.value
            ):
                issues.append(ImportIssue(line, "negative delta against neighboring reading"))
                continue
            if previous is not None and max_increase is not None:
                increase = (reading.value - previous.value) * meters[meter_id].multiplier
                if increase > max_increase:
                    issues.append(ImportIssue(line, "increase exceeds the configured limit", "warning"))
            accepted.append(reading)
            previous = reading
    return accepted, sorted(issues, key=lambda issue: issue.line)
