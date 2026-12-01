"""Price and analyze the same stored hourly intervals for one demo office."""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from backend.analytics.archive import DemoArchive
from backend.analytics.model import HourlyObservation, Office
from backend.analytics.night import detect_night_overuse
from backend.database import Database
from backend.resources.accounting import Interval, Meter, clip
from backend.resources.repository import RegisteredMeter, ResourceStore, utc_text
from backend.resources.service import calculate_charges
from backend.savings.recommendations import recommend_night
from demo.workflow_bridge import import_rows, period_bounds, register_archive_tariffs


def _ledger_prices(charge: dict) -> dict:
    prices = {}
    for part in charge["pieces"]:
        if part["estimated"] or part["tariff_id"] is None:
            continue
        key = part["start"], part["end"]
        if key in prices:
            raise ValueError("multiple ledger prices for the same interval")
        prices[key] = part["tariff_id"], Decimal(part["rate"])
    return prices


class RegistrySchedule:
    def __init__(self, office):
        self.zone = ZoneInfo(office["timezone"])
        self.week = office["weekly_schedule"]
        self.exceptions = {date.fromisoformat(row["date"]): row["intervals"]
                           for row in office["schedule_exceptions"]}
        self.revision = office["version"]

    def is_open(self, left, right):
        day = left.astimezone(self.zone).date()
        previous = day - timedelta(days=1) if day > date.min else day
        windows = []
        for ordinal in range(previous.toordinal(), right.astimezone(self.zone).date().toordinal() + 1):
            local_day = date.fromordinal(ordinal)
            for interval in self.exceptions.get(local_day, self.week[local_day.weekday()]):
                end_day = local_day + timedelta(days=int(interval["next_day"]))
                start = datetime.combine(local_day, time.fromisoformat(interval["start"]), self.zone).astimezone(timezone.utc)
                end = datetime.combine(end_day, time.fromisoformat(interval["end"]), self.zone).astimezone(timezone.utc)
                if start < right and end > left and start < end:
                    windows.append((max(left, start), min(right, end)))
        if not windows:
            return False
        covered = left
        for start, end in sorted(windows):
            if start > covered:
                return None
            covered = max(covered, end)
        return True if covered == right else None


@dataclass(frozen=True)
class PreparedHourly:
    start: date
    end: date
    lookback_days: int
    meter_id: str
    contexts: dict
    schedule: dict
    registry_schedule: RegistrySchedule | None = None

    @property
    def meter_ids(self):
        return (self.meter_id,)

    @property
    def records(self):
        return ((self.meter_id, row.end, row.quantity, row.unit, row.start)
                for row in self.contexts.values() if row.quantity is not None)


def _opening_windows(archive, office, start, end):
    zone = ZoneInfo(office.timezone)
    raw_calendar = archive._calendar({office.id}, start.isoformat(), end.isoformat())
    clock = re.search(r"\b[0-2][0-9]:[0-5][0-9]\b", archive.schedules[office.id])
    opening = time.fromisoformat(clock.group()) if clock else None
    windows = {}
    for (_, day), (hours, _) in raw_calendar.items():
        day = date.fromisoformat(day)
        if hours == 0:
            windows[day] = None
        elif hours is not None and opening is not None:
            opened = datetime.combine(day, opening, zone).astimezone(timezone.utc)
            windows[day] = opened, opened + timedelta(microseconds=int(hours * 3_600_000_000))
    return windows


def _is_open(calendar, day, left, right):
    if day not in calendar:
        return None
    if calendar[day] is None:
        return False
    opened, closed = calendar[day]
    if right <= opened or left >= closed:
        return False
    if left >= opened and right <= closed:
        return True
    return None


def _analytics_rows(confirmed, prepared, prices, office, uploaded):
    zone = ZoneInfo(office.timezone)
    for entry in confirmed:
        key = entry["interval_start"], entry["measured_at"]
        left, right = map(datetime.fromisoformat, key)
        day = left.astimezone(zone).date()
        tariff_id, rate = prices.get(key, (None, None))
        if uploaded:
            is_open, quality = _is_open(prepared.schedule, day, left, right), "confirmed"
        else:
            context = prepared.contexts[key]
            if day != context.day or entry["unit"] != context.unit:
                raise ValueError("stored interval and local operating context do not match")
            if tariff_id is not None and (tariff_id, rate) != (context.tariff_id, context.unit_rate):
                raise ValueError("applicable ledger tariff does not match the archive")
            is_open, quality = context.is_open, context.quality
        if prepared.registry_schedule is not None:
            is_open = prepared.registry_schedule.is_open(left, right)
        yield HourlyObservation(
            office.id, day, left, right, Decimal(entry["value"]), entry["unit"],
            is_open, quality, rate, tariff_id,
        )


def prepare_hourly(store, archive, office, *, start, end, uploaded=False, registry_schedule=None):
    period_bounds(office, start, end)
    lookback_days = 42
    history_start = start - timedelta(days=min(lookback_days, (start - date.min).days))
    if not archive.applicable("electricity", [office]):
        raise ValueError("electricity is not applicable to this office")
    meter_id = f"{office.id}/electricity/hourly-demo"
    unit = archive.resources["electricity"]
    contexts = {}
    schedule = {}
    if uploaded:
        if registry_schedule is None:
            schedule = _opening_windows(archive, office, history_start, end)
    else:
        for row in archive.hourly(office, history_start, end):
            if row.unit != unit:
                raise ValueError("unexpected unit for the hourly archive series")
            key = utc_text(row.start), utc_text(row.end)
            if key in contexts:
                raise ValueError("duplicate hourly interval in archive")
            contexts[key] = row
    installed_at, removed_at = period_bounds(office, history_start, end)
    meter = Meter(meter_id, office.id, "electricity", unit, installed_at, removed_at)
    store.register_meter(RegisteredMeter(meter, "DEMO-HOURLY", kind="interval"))
    register_archive_tariffs(store, archive, office, "electricity")
    return PreparedHourly(start, end, lookback_days, meter_id, contexts, schedule, registry_schedule)


def report_hourly(store, archive, office, prepared, *, imported, uploaded=False):
    start, end = prepared.start, prepared.end
    start_bound, end_bound = period_bounds(office, start, end)
    calculation = calculate_charges(
        store, office_id=office.id, start=start_bound, end=end_bound,
        region_id=office.region_id, timezone_name=office.timezone,
    )
    charge, = calculation["resources"]
    tariff_ids = sorted({part["tariff_id"] for part in charge["pieces"] if part["tariff_id"]})
    tax_bases = {archive.rates[tariff_id]["vat_mode"] or None for tariff_id in tariff_ids}
    tax_basis = next(iter(tax_bases)) if len(tax_bases) == 1 else None
    prices = _ledger_prices(charge) if tax_basis is not None else {}
    rows = list(_analytics_rows(
        store.readings(prepared.meter_id, confirmed_only=True), prepared, prices, office, uploaded,
    ))
    result = detect_night_overuse(
        rows, office_id=office.id, timezone_name=office.timezone,
        start=start, end=end, lookback_days=prepared.lookback_days,
    )

    report_intervals = [piece for row in rows
                        if (piece := clip(Interval(row.start, row.end, row.quantity), start_bound, end_bound)) is not None]
    observed_total = sum((piece.quantity for piece in report_intervals), Decimal(0)) if report_intervals else None
    if observed_total is not None and Decimal(charge["observed_quantity_subtotal"]) != observed_total:
        raise ValueError("hourly accounting subtotal and imported analytics volume disagree")
    issues = list(charge["issues"])
    if tariff_ids and tax_basis is None:
        issues.append("a single known archive tax basis is required for monetary totals")
    source = {**archive.evidence(), "observation_kind": "modeled_hourly_profile",
              "source_tables": ["electricity_hourly.csv", "office_day.csv", "offices.csv", "tariffs.csv"]}
    if uploaded:
        source.update(data_origin="uploaded_unverified", archive_data_origin="synthetic",
                      observation_kind="uploaded_hourly_profile",
                      source_tables=["office_day.csv", "offices.csv", "tariffs.csv"])
    schedule_source = "registered opening time and daily opening duration"
    if prepared.registry_schedule is not None:
        schedule_source = "registry_weekly_schedule"
        source.update(schedule_revision=prepared.registry_schedule.revision,
                      schedule_timezone=prepared.registry_schedule.zone.key)
    return {
        "office_id": office.id,
        "mode": "hourly",
        "status": result["status"],
        "source": source,
        "period": {"start": start, "end_exclusive": end, "timezone": office.timezone},
        "import": imported,
        "accounting": {
            "calculation_id": calculation["id"],
            "resource": charge["resource"],
            "unit": charge["unit"],
            "quantity": charge["quantity"],
            "observed_quantity_subtotal": charge["observed_quantity_subtotal"],
            "estimated": charge["estimated"],
            "variable_charge_rub": charge["variable_charge_rub"] if tax_basis is not None else None,
            "tariff_ids": tariff_ids,
            "tariffs": [{"id": tariff_id, "unit_rate": archive.rates[tariff_id]["unit_rate"],
                         "unit": archive.rates[tariff_id]["unit"]} for tariff_id in tariff_ids],
            "tax_basis": tax_basis,
            "scope": calculation["scope"],
            "issues": issues,
        },
        "analytics_input": {
            "stored_training_intervals": len(rows) - len(report_intervals),
            "stored_period_intervals": len(report_intervals),
            "period_quantity_subtotal": observed_total,
            "meter_id": prepared.meter_id,
            "closed_hours_source": schedule_source,
        },
        "hourly_readings": [
            {"day": row.day, "start": utc_text(row.start), "end": utc_text(row.end), "quantity": row.quantity}
            for row in rows if start <= row.day < end
        ],
        "analytics": result,
        "recommendations": recommend_night(result, dataset_id=source["dataset_id"]),
    }



def run_hourly(
    archive: DemoArchive, office: Office, *, start: date, end: date,
    database: Database | None = None, registry_schedule=None,
) -> dict:
    with ResourceStore.temporary(database) as store:
        prepared = prepare_hourly(store, archive, office, start=start, end=end, registry_schedule=registry_schedule)
        receipt = import_rows(store, office.id, prepared.records)
        return report_hourly(store, archive, office, prepared, imported=receipt)
