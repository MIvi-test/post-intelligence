"""Calculate a local calendar month directly from the demo ZIP."""

import argparse
import csv
import json
from collections import defaultdict
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from io import TextIOWrapper
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

from backend.resources.accounting import (
    Meter,
    Reading,
    Tariff,
    clip,
    consumption,
    rubles,
    variable_charges,
)
from backend.resources.imports import preview_csv


def rows(archive: ZipFile, table: str):
    with archive.open(f"{table}.csv") as raw, TextIOWrapper(raw, encoding="utf-8") as stream:
        yield from csv.DictReader(stream)


def month_bounds(month: str, zone: ZoneInfo):
    start = date.fromisoformat(f"{month}-01")
    end = (
        date(start.year + 1, 1, 1)
        if start.month == 12
        else date(start.year, start.month + 1, 1)
    )
    return datetime.combine(start, time.min, zone), datetime.combine(end, time.min, zone)


def meter_report(meters, readings, tariffs, start, end):
    quantities, amounts, issues = [], [], []
    estimated = False
    incomplete = False
    lifetime_cursor = start
    for meter in sorted(meters, key=lambda item: item.installed_at):
        intervals, meter_issues = consumption(meter, readings[meter.id])
        issues.extend(meter_issues)
        covered_from = max(start, meter.installed_at)
        covered_until = min(end, meter.removed_at or end)
        if covered_from > lifetime_cursor:
            incomplete = True
        lifetime_cursor = max(lifetime_cursor, covered_until)
        cursor = covered_from
        for interval in intervals:
            piece = clip(interval, covered_from, covered_until)
            if piece is None:
                continue
            if cursor < piece.start:
                incomplete = True
            cursor = piece.end
            quantities.append(piece.quantity)
            for charge in variable_charges(piece, tariffs):
                estimated |= charge.interval.estimated
                amounts.append(charge.amount)
        if cursor < covered_until:
            incomplete = True
    return quantities, amounts, issues, estimated, incomplete or lifetime_cursor < end


def report(archive: ZipFile, office_id: str, month: str, import_path: Path | None):
    office = next((row for row in rows(archive, "offices") if row["id"] == office_id), None)
    if office is None:
        raise ValueError(f"unknown office: {office_id}")
    zone = ZoneInfo(office["timezone"])
    start, end = month_bounds(month, zone)
    meters = {}
    primary = defaultdict(list)
    for row in rows(archive, "meters"):
        if row["office_id"] != office_id:
            continue
        removed_at = datetime.fromisoformat(row["removed_at"]) if row["removed_at"] else None
        meter = Meter(
            row["id"], office_id, row["resource"], row["unit"],
            datetime.fromisoformat(row["installed_at"]), removed_at, Decimal(row["multiplier"]),
        )
        meters[meter.id] = meter
        if row["aggregation_role"] != "primary":
            continue
        if meter.installed_at < end and (meter.removed_at is None or meter.removed_at > start):
            primary[(meter.resource, meter.unit)].append(meter)

    applicable = {
        row["resource"] for row in rows(archive, "office_resources")
        if row["office_id"] == office_id
    }
    resource_types = {row["name"]: row for row in rows(archive, "resource_types")}

    readings = defaultdict(list)
    for row in rows(archive, "readings"):
        if row["meter_id"] in meters and row["status"] == "confirmed":
            readings[row["meter_id"]].append(Reading(
                row["meter_id"], datetime.fromisoformat(row["measured_at"]),
                Decimal(row["value"]), row["unit"],
            ))

    tariffs = defaultdict(list)
    for row in rows(archive, "tariffs"):
        if row["region_id"] == office["region_id"] and row["currency"] == "RUB":
            tariffs[(row["resource"], row["unit"])].append(Tariff(
                row["id"],
                datetime.combine(date.fromisoformat(row["valid_from"]), time.min, zone),
                datetime.combine(date.fromisoformat(row["valid_to"]), time.min, zone),
                Decimal(row["unit_rate"]),
            ))

    result = {"office_id": office_id, "month": month, "timezone": zone.key,
              "currency": "RUB", "scope": "variable_charges", "data_origin": "synthetic",
              "resources": []}
    for resource in sorted(applicable):
        definition = resource_types[resource]
        unit = definition["unit"]
        usage_resource = definition["parent_resource_id"] or resource
        active = primary.get((usage_resource, unit), [])
        quantities, amounts, issues, estimated, incomplete = meter_report(
            active, readings, tariffs.get((resource, unit), []), start, end
        )
        full_quantity = bool(active) and not incomplete
        priced = all(amount is not None for amount in amounts)
        if not active:
            issues.append("no active primary meter")
        elif incomplete:
            issues.append("part of the active meter period has no usable readings")
        if not priced:
            issues.append("tariff missing for part of measured consumption")
        result["resources"].append({
            "resource": resource,
            "unit": unit,
            "quantity": str(sum(quantities)) if full_quantity else None,
            "observed_quantity_subtotal": str(sum(quantities)) if quantities else None,
            "variable_charge_rub": str(rubles(sum(amounts))) if full_quantity and priced else None,
            "estimated": estimated,
            "derived_from": usage_resource if usage_resource != resource else None,
            "issues": issues,
        })

    if import_path is not None:
        with import_path.open(encoding="utf-8-sig", newline="") as source:
            accepted, issues = preview_csv(
                source, meters, [item for records in readings.values() for item in records],
            )
        result["import_preview"] = {
            "accepted": len(accepted),
            "issues": [{"line": item.line, "message": item.message} for item in issues],
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("office_id")
    parser.add_argument("month", help="YYYY-MM in the time zone of the office")
    parser.add_argument("--preview-csv", type=Path)
    args = parser.parse_args()
    try:
        with ZipFile(args.archive) as archive:
            result = report(archive, args.office_id, args.month, args.preview_csv)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, BadZipFile, csv.Error, InvalidOperation, KeyError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
