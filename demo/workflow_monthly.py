"""Compare exact local calendar months from imported cumulative readings."""

from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal

from backend.analytics.archive import DemoArchive
from backend.analytics.model import Office
from backend.resources.accounting import Meter
from backend.resources.repository import RegisteredMeter, ResourceStore
from backend.resources.service import calculate_charges
from demo.workflow_bridge import archive_rows, import_rows, period_bounds, register_archive_tariffs


def _month_days(start: date, end: date) -> int:
    if (
        start.day != 1 or end.day != 1
        or end.year * 12 + end.month != start.year * 12 + start.month + 1
    ):
        raise ValueError("monthly mode requires a full local calendar month for each period")
    return (end - start).days


def _primary_meters(archive, office, resource, unit, windows):
    result = []
    for row in archive_rows(archive, "meters"):
        if row["office_id"] != office.id or row["resource"] != resource or row["aggregation_role"] != "primary":
            continue
        if row["unit"] != unit:
            raise ValueError(f"primary meter {row['id']} has incompatible unit: {row['unit']}")
        installed = datetime.fromisoformat(row["installed_at"])
        removed = datetime.fromisoformat(row["removed_at"]) if row["removed_at"] else None
        if any(installed < end and (removed is None or removed > start) for start, end in windows):
            result.append(RegisteredMeter(
                Meter(row["id"], office.id, resource, unit, installed, removed, Decimal(row["multiplier"])),
                row["serial"], verification_due=row["verification_due"] or None,
            ))
    return result


def _readings(archive, meter_ids, windows):
    records = []
    for row in archive_rows(archive, "readings"):
        if row["meter_id"] not in meter_ids or row["status"] != "confirmed":
            continue
        when = datetime.fromisoformat(row["measured_at"])
        if any(start <= when <= end for start, end in windows):
            records.append((row["meter_id"], when, Decimal(row["value"]), row["unit"], None))
    return records


def _report(store, archive, office, entries, window, dates, available_boundaries):
    start, end = window
    missing = []
    for entry in entries:
        meter = entry.meter
        left = max(start, meter.installed_at)
        right = min(end, meter.removed_at or end)
        if left >= right:
            continue
        for boundary in (left, right):
            if boundary not in available_boundaries[meter.id]:
                missing.append({"meter_id": meter.id, "at": boundary})

    report = calculate_charges(
        store, office_id=office.id, start=start, end=end, region_id=office.region_id,
        timezone_name=office.timezone,
    )
    reading = report["resources"][0]
    quantity = Decimal(reading["quantity"]) if not missing and reading["quantity"] is not None else None
    tariff_ids = sorted({part["tariff_id"] for part in reading["pieces"] if part["tariff_id"]})
    tax_bases = {archive.rates[tariff_id]["vat_mode"] or None for tariff_id in tariff_ids}
    tax_basis = next(iter(tax_bases)) if len(tax_bases) == 1 else None
    charge = (
        Decimal(reading["variable_charge_rub"])
        if quantity is not None and not reading["estimated"] and reading["variable_charge_rub"] is not None
        and tax_basis is not None
        else None
    )
    issues = list(reading["issues"])
    if missing:
        issues.append("exact monthly or replacement reading boundary is missing")
    if reading["estimated"]:
        issues.append("an allocation estimate is outside exact monthly comparison scope")
    if reading["variable_charge_rub"] is not None and tax_basis is None:
        issues.append("a single known archive tax basis is required for price comparison")
    return {
        "start": dates[0],
        "end_exclusive": dates[1],
        "calculation_id": report["id"],
        "quantity": quantity,
        "variable_charge_rub": charge,
        "tariff_ids": tariff_ids,
        "tax_basis": tax_basis,
        "missing_exact_boundaries": missing,
        "estimated_allocation_present": reading["estimated"],
        "issues": issues,
    }


def _difference(value, reference, factor, reference_factor):
    current = value / factor if value is not None else None
    prior = reference / reference_factor if reference is not None else None
    absolute = current - prior if current is not None and prior is not None else None
    relative = absolute / prior if absolute is not None and prior else None
    return {"current": current, "reference": prior, "absolute": absolute, "relative": relative}


def run_monthly(
    archive: DemoArchive,
    office: Office,
    *,
    resource: str,
    start: date,
    end: date,
    reference_start: date,
    reference_end: date,
    normalize_daily: bool = False,
) -> dict:
    """Compare complete months while retaining the archive's synthetic provenance."""
    days, ref_days = _month_days(start, end), _month_days(reference_start, reference_end)
    if not normalize_daily and days != ref_days:
        raise ValueError("monthly comparison requires equal day counts or explicit daily normalization")
    current_window = period_bounds(office, start, end)
    reference_window = period_bounds(office, reference_start, reference_end)
    windows = (current_window, reference_window)

    applicable = office.id in archive.applicable(resource, [office])
    unit = archive.resources[resource]
    result = {
        "status": "unavailable",
        "mode": "monthly",
        "office_id": office.id,
        "resource": resource,
        "unit": unit,
        "currency": "RUB",
        "timezone": office.timezone,
        "source": {
            **archive.evidence(),
            "readings": "synthetic_cumulative_registers",
            "tariffs": "synthetic_variable_tariffs",
        },
        "import": None,
        "current": None,
        "reference": None,
        "comparison": None,
        "diagnosis": {"status": "unavailable", "reason": "monthly_totals_do_not_resolve_closed_hours"},
        "recommendations": [],
    }
    if not applicable:
        return {**result, "reason": "resource_not_applicable"}
    meters = _primary_meters(archive, office, resource, unit, windows)
    if not meters:
        return {**result, "reason": "no_primary_cumulative_meter"}

    records = _readings(archive, {entry.meter.id for entry in meters}, windows)
    with closing(ResourceStore(":memory:")) as store:
        for entry in meters:
            store.register_meter(entry)
        register_archive_tariffs(store, archive, office, resource)
        imported = import_rows(store, office.id, records)
        boundaries = defaultdict(set)
        for entry in meters:
            boundaries[entry.meter.id].update(
                datetime.fromisoformat(row["measured_at"])
                for row in store.readings(entry.meter.id, confirmed_only=True)
            )
        current = _report(store, archive, office, meters, current_window, (start, end), boundaries)
        reference = _report(
            store, archive, office, meters, reference_window, (reference_start, reference_end), boundaries,
        )

    divisor, ref_divisor = (days, ref_days) if normalize_daily else (1, 1)
    quantity = _difference(current["quantity"], reference["quantity"], divisor, ref_divisor)
    same_tax_basis = current["tax_basis"] == reference["tax_basis"]
    money = _difference(
        current["variable_charge_rub"],
        reference["variable_charge_rub"] if same_tax_basis else None,
        divisor, ref_divisor,
    )
    if quantity["absolute"] is None:
        status = "unavailable"
    elif money["absolute"] is None:
        status = "partial"
    else:
        status = "available"
    return {
        **result,
        "status": status,
        "import": imported,
        "current": current,
        "reference": reference,
        "comparison": {
            "daily_normalized": normalize_daily,
            "quantity": quantity,
            "quantity_unit": f"{unit}/day" if normalize_daily else unit,
            "variable_charge_rub": money,
            "cost_unit": "RUB/day" if normalize_daily else "RUB",
            "tax_basis_matches": same_tax_basis if current["variable_charge_rub"] is not None
            and reference["variable_charge_rub"] is not None else None,
        },
    }
