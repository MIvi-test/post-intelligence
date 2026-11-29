"""Price and analyze the same stored hourly intervals for one demo office."""

from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from backend.analytics.archive import DemoArchive
from backend.analytics.model import HourlyObservation, Office
from backend.analytics.night import detect_night_overuse
from backend.resources.accounting import Meter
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


def _analytics_rows(
    confirmed: list[dict], contexts: dict, prices: dict, office: Office,
    start: date, end: date,
):
    zone = ZoneInfo(office.timezone)
    for entry in confirmed:
        key = entry["interval_start"], entry["measured_at"]
        context = contexts[key]
        left, right = map(datetime.fromisoformat, key)
        day = left.astimezone(zone).date()
        if day != context.day or entry["unit"] != context.unit:
            raise ValueError("stored interval and local operating context do not match")
        tariff_id, rate = prices.get(key, (None, None))
        if (
            tariff_id is not None and start <= day < end
            and (tariff_id, rate) != (context.tariff_id, context.unit_rate)
        ):
            raise ValueError("applicable ledger tariff does not match the archive")
        yield HourlyObservation(
            office.id, day, left, right, Decimal(entry["value"]), entry["unit"],
            context.is_open, context.quality, rate, tariff_id,
        )


def run_hourly(archive: DemoArchive, office: Office, *, start: date, end: date) -> dict:
    start_bound, end_bound = period_bounds(office, start, end)
    lookback_days = 42
    history_start = start - timedelta(days=min(lookback_days, (start - date.min).days))
    applicable = archive.applicable("electricity", [office])
    if not applicable:
        raise ValueError("electricity is not applicable to this office")
    meter_id = f"{office.id}/electricity/hourly-demo"
    unit = archive.resources["electricity"]
    contexts = {}
    for row in archive.hourly(office, history_start, end):
        if row.unit != unit:
            raise ValueError("unexpected unit for the hourly archive series")
        key = utc_text(row.start), utc_text(row.end)
        if key in contexts:
            raise ValueError("duplicate hourly interval in archive")
        contexts[key] = row

    installed_at, _ = period_bounds(office, history_start, end)
    with closing(ResourceStore(":memory:")) as store:
        meter = Meter(meter_id, office.id, "electricity", unit, installed_at)
        store.register_meter(RegisteredMeter(meter, "DEMO-HOURLY", kind="interval"))
        register_archive_tariffs(store, archive, office, "electricity")
        receipt = import_rows(
            store, office.id,
            ((meter_id, row.end, row.quantity, row.unit, row.start)
             for row in contexts.values() if row.quantity is not None),
        )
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
            store.readings(meter_id, confirmed_only=True), contexts, prices, office, start, end,
        ))
        result = detect_night_overuse(
            rows, office_id=office.id, timezone_name=office.timezone,
            start=start, end=end, lookback_days=lookback_days,
        )

    report_rows = [row for row in rows if start <= row.day < end]
    observed_total = sum((row.quantity for row in report_rows), Decimal(0)) if report_rows else None
    if observed_total is not None and Decimal(charge["observed_quantity_subtotal"]) != observed_total:
        raise ValueError("hourly accounting subtotal and imported analytics volume disagree")
    issues = list(charge["issues"])
    if tariff_ids and tax_basis is None:
        issues.append("a single known archive tax basis is required for monetary totals")
    source = {**archive.evidence(), "observation_kind": "modeled_hourly_profile",
              "source_tables": ["electricity_hourly.csv", "office_day.csv", "offices.csv", "tariffs.csv"]}
    return {
        "office_id": office.id,
        "mode": "hourly",
        "status": result["status"],
        "source": source,
        "period": {"start": start, "end_exclusive": end, "timezone": office.timezone},
        "import": receipt,
        "accounting": {
            "calculation_id": calculation["id"],
            "resource": charge["resource"],
            "unit": charge["unit"],
            "quantity": charge["quantity"],
            "observed_quantity_subtotal": charge["observed_quantity_subtotal"],
            "variable_charge_rub": charge["variable_charge_rub"] if tax_basis is not None else None,
            "tariff_ids": tariff_ids,
            "tax_basis": tax_basis,
            "scope": calculation["scope"],
            "issues": issues,
        },
        "analytics_input": {
            "stored_training_intervals": len(rows) - len(report_rows),
            "stored_period_intervals": len(report_rows),
            "period_quantity_subtotal": observed_total,
            "meter_id": meter_id,
            "closed_hours_source": "registered opening time and daily opening duration",
        },
        "analytics": result,
        "recommendations": recommend_night(result, dataset_id=source["dataset_id"]),
    }
