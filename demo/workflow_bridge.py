"""Adapt PEI demo input to the module-local resource ledger."""

import csv
from collections.abc import Iterable
from datetime import date, datetime, time
from decimal import Decimal
from io import StringIO, TextIOWrapper
from zoneinfo import ZoneInfo

from backend.analytics.archive import DemoArchive
from backend.analytics.model import Office
from backend.resources.billing import TariffVersion
from backend.resources.repository import ResourceStore, utc_text
from backend.resources.service import register_tariff


def archive_rows(archive: DemoArchive, table: str):
    with archive.archive.open(f"{table}.csv") as raw, TextIOWrapper(raw, encoding="utf-8") as source:
        yield from csv.DictReader(source, strict=True)


def period_bounds(office: Office, start: date, end: date) -> tuple[datetime, datetime]:
    if start >= end:
        raise ValueError("end must be after start")
    zone = ZoneInfo(office.timezone)
    return datetime.combine(start, time.min, zone), datetime.combine(end, time.min, zone)


def register_archive_tariffs(
    store: ResourceStore, archive: DemoArchive, office: Office, resource: str,
) -> list[str]:
    ids = []
    for row in archive.rates.values():
        if row["region_id"] != office.region_id or row["resource"] != resource:
            continue
        if row["unit"] != archive.resources[resource]:
            raise ValueError(f"unexpected unit for tariff {row['id']}")
        left, right = period_bounds(
            office, date.fromisoformat(row["valid_from"]), date.fromisoformat(row["valid_to"]),
        )
        register_tariff(store, TariffVersion(
            row["id"], 1, left, right, Decimal(row["unit_rate"]), resource, row["unit"],
            region_id=office.region_id, source=f"{archive.manifest['dataset_id']}:{row['vat_mode']}",
        ))
        ids.append(row["id"])
    return sorted(ids)


def import_rows(
    store: ResourceStore, office_id: str,
    records: Iterable[tuple[str, datetime, Decimal, str, datetime | None]],
) -> dict:
    source = StringIO(newline="")
    writer = csv.writer(source)
    writer.writerow(("meter_id", "measured_at", "value", "unit", "interval_start"))
    meter_ids = set()
    count = 0
    for meter_id, end, quantity, unit, start in records:
        writer.writerow((meter_id, utc_text(end), str(quantity), unit, utc_text(start) if start else ""))
        meter_ids.add(meter_id)
        count += 1
    if not count:
        return {"batch_id": None, "source_rows": 0, "applied_rows": 0, "repeat_added_rows": None, "issues": []}

    actor = "demo-operator"
    key, preview = store.stage_import(source.getvalue(), office_id=office_id, actor=actor, origin="csv")
    if any(issue["severity"] == "error" for issue in preview["issues"]):
        raise ValueError(f"demo import validation failed: {preview['issues']}")
    receipt = store.confirm_import(key, actor=actor)
    if receipt["status"] != "confirmed":
        raise ValueError(f"demo import was not confirmed: {receipt['issues']}")
    before = sum(len(store.readings(meter_id, confirmed_only=True)) for meter_id in meter_ids)
    replay = store.confirm_import(key, actor=actor)
    after = sum(len(store.readings(meter_id, confirmed_only=True)) for meter_id in meter_ids)
    if replay != receipt or before != after:
        raise ValueError("repeated confirmation changed the import receipt or ledger")
    return {"batch_id": key, "source_rows": count, "applied_rows": receipt["applied"],
            "repeat_added_rows": after - before, "issues": receipt["issues"]}
