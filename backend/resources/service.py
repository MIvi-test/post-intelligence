"""Internal use cases for tariff revisions and reproducible charge calculations."""

import csv
import json
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import TextIO

from backend.resources.accounting import Reading, clip, consumption, rubles
from backend.resources.billing import IntervalReading, TariffVersion, interval_consumption, tariff_charges
from backend.resources.repository import ResourceStore, utc_text


def _tariff(tariff_id: str, version: int, data: dict) -> TariffVersion:
    normalized = dict(data)
    normalized["start"] = datetime.fromisoformat(data["start"])
    normalized["end"] = datetime.fromisoformat(data["end"])
    normalized["rate"] = Decimal(data["rate"])
    return TariffVersion(tariff_id, version, **normalized)


def _validate_tariffs(versions: list[tuple[str, int, dict]]) -> None:
    groups = defaultdict(list)
    for tariff_id, version, payload in versions:
        tariff = _tariff(tariff_id, version, payload)
        if not all(value.strip() for value in (tariff.id, tariff.resource, tariff.unit, tariff.source)):
            raise ValueError("tariff id, resource, unit and source are required")
        if tariff.vat_included is not None and type(tariff.vat_included) is not bool:
            raise ValueError("vat_included must be boolean or unknown")
        if not tariff.rate.is_finite() or tariff.rate < 0:
            raise ValueError("tariff rate must be finite and nonnegative")
        start, end = utc_text(tariff.start), utc_text(tariff.end)
        if start >= end:
            raise ValueError("tariff period must have positive duration")
        region = tariff.region_id if tariff.office_id is None else None
        key = tariff.resource, tariff.unit, tariff.office_id, region, tariff.category, tariff.band
        groups[key].append((start, end, tariff.id))
    for periods in groups.values():
        last_end = None
        for start, end, tariff_id in sorted(periods):
            if last_end is not None and start < last_end:
                raise ValueError(f"{tariff_id}: overlapping tariffs in the same scope")
            last_end = end


def register_tariff(store: ResourceStore, tariff: TariffVersion) -> int:
    """Publish a tariff revision and preserve all previous definitions."""
    fields = asdict(tariff)
    fields.pop("id")
    fields.pop("version")
    fields.update(start=utc_text(tariff.start), end=utc_text(tariff.end), rate=str(tariff.rate))
    return store.save_tariff(tariff.id, fields, validate=_validate_tariffs)


def office_tariffs(store: ResourceStore, office_id: str) -> list[TariffVersion]:
    """Return current definitions of office-level rate periods."""
    current = {row["id"]: row for row in store.tariff_versions()}
    tariffs = [_tariff(row["id"], row["version"], json.loads(row["payload"])) for row in current.values()]
    return sorted((tariff for tariff in tariffs if tariff.office_id == office_id), key=lambda item: item.start)


def _meter_intervals(entry, readings, start, end):
    meter = entry.meter
    if entry.kind == "interval":
        return interval_consumption(
            meter,
            [IntervalReading(
                row["meter_id"], datetime.fromisoformat(row["interval_start"]),
                datetime.fromisoformat(row["measured_at"]), Decimal(row["value"]), row["unit"],
            ) for row in readings],
            start=start, end=end,
        )
    intervals, issues = consumption(meter, [
        Reading(row["meter_id"], datetime.fromisoformat(row["measured_at"]),
                Decimal(row["value"]), row["unit"], bool(row["rollover"]))
        for row in readings
    ])
    included = [piece for item in intervals if (piece := clip(item, start, end)) is not None]
    return included, issues


def _resource_total(store, entries, tariffs, start, end, *, resource, unit, scope):
    cursor = start
    complete = bool(entries)
    estimated = False
    subtotal = Decimal(0)
    issues = []
    pieces = []
    versions = []
    for entry in sorted(entries, key=lambda item: item.meter.installed_at):
        meter = entry.meter
        left, right = max(start, meter.installed_at), min(end, meter.removed_at or end)
        if left >= right:
            continue
        if cursor < left:
            complete = False
        cursor = max(cursor, right)
        confirmed = store.readings(meter.id, confirmed_only=True)
        intervals, meter_issues = _meter_intervals(entry, confirmed, left, right)
        issues.extend(meter_issues)
        covered = left
        for interval in intervals:
            if interval.start > covered:
                complete = False
            covered = interval.end
            subtotal += interval.quantity
            for charge in tariff_charges(interval, tariffs, resource=resource, unit=unit, **scope):
                estimated |= charge.interval.estimated
                tariff = charge.tariff
                pieces.append({
                    "meter_id": meter.id,
                    "start": utc_text(charge.interval.start),
                    "end": utc_text(charge.interval.end),
                    "quantity": str(charge.interval.quantity),
                    "estimated": charge.interval.estimated,
                    "rate": str(tariff.rate) if tariff else None,
                    "tariff_id": tariff.id if tariff else None,
                    "tariff_version": tariff.version if tariff else None,
                    "vat_included": tariff.vat_included if tariff else None,
                    "tariff_source": tariff.source if tariff else None,
                    "amount": str(charge.amount) if charge.amount is not None else None,
                })
        if covered < right:
            complete = False
        versions.extend({"id": row["id"], "revision": row["revision"]} for row in confirmed)

    complete &= cursor >= end
    priced = all(piece["amount"] is not None for piece in pieces)
    tax_bases = {piece["vat_included"] for piece in pieces if piece["amount"] is not None}
    if not complete:
        issues.append("missing consumption within the report period")
    if not priced:
        issues.append("missing applicable tariff")
    if len(tax_bases) > 1:
        issues.append("tariff tax bases differ")
    amount = None
    if complete and priced and len(tax_bases) == 1:
        amount = str(rubles(sum((Decimal(piece["amount"]) for piece in pieces), Decimal(0))))
    return {
        "resource": resource,
        "unit": unit,
        "quantity": str(subtotal) if complete else None,
        "observed_quantity_subtotal": str(subtotal) if pieces else None,
        "variable_charge_rub": amount,
        "estimated": estimated,
        "issues": issues,
        "reading_versions": versions,
        "pieces": pieces,
    }


def charge_snapshot(
    store: ResourceStore, *, office_id: str, start: datetime, end: datetime,
    region_id: str | None = None, category: str | None = None, band: str | None = None,
    timezone_name: str | None = None,
) -> dict:
    """Read a consistent local snapshot without persisting a calculation."""
    if utc_text(start) >= utc_text(end):
        raise ValueError("report period must have positive duration")
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    scope = {"office_id": office_id, "region_id": region_id, "category": category, "band": band}
    groups = defaultdict(list)
    with store.transaction():
        for entry in store.meters(office_id):
            if entry.include_in_total:
                groups[(entry.meter.resource, entry.meter.unit)].append(entry)
        if not groups:
            raise ValueError("office has no primary meters")
        tariffs = [_tariff(row["id"], row["version"], json.loads(row["payload"]))
                   for row in store.tariff_versions()]
        resources = [
            _resource_total(store, entries, tariffs, start, end, resource=resource, unit=unit, scope=scope)
            for (resource, unit), entries in sorted(groups.items())
        ]
    return {
        **scope, "start": utc_text(start), "end": utc_text(end),
        "timezone": timezone_name, "currency": "RUB", "scope": "variable_charges",
        "resources": resources,
    }


def calculate_charges(
    store: ResourceStore, *, office_id: str, start: datetime, end: datetime,
    region_id: str | None = None, category: str | None = None, band: str | None = None,
    timezone_name: str | None = None,
) -> dict:
    snapshot = charge_snapshot(store, office_id=office_id, start=start, end=end,
                               region_id=region_id, category=category, band=band,
                               timezone_name=timezone_name)
    return store.get_calculation(store.save_calculation(snapshot))


def charge_table(calculation: dict):
    fields = ("calculation_id", "office_id", "start", "end", "resource", "unit", "currency",
              "quantity", "variable_charge_rub", "estimated", "issues")
    yield fields
    for row in calculation["resources"]:
        data = {**calculation, **row, "calculation_id": calculation["id"],
                "issues": "; ".join(row["issues"])}
        yield tuple(data[field] for field in fields)


def write_charge_csv(calculation: dict, target: TextIO) -> None:
    writer = csv.writer(target)
    for row in charge_table(calculation):
        writer.writerow([
            "'" + value if isinstance(value, str)
            and (value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@")))
            else value
            for value in row
        ])
