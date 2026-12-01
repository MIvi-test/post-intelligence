"""Compare exact local calendar months from imported cumulative readings."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from backend.analytics.archive import DemoArchive
from backend.analytics.model import Office
from backend.database import Database
from backend.resources.accounting import Meter
from backend.resources.repository import RegisteredMeter, ResourceStore
from backend.resources.service import calculate_charges, charge_snapshot
from demo.home_rollup import archive_months
from demo.workflow_bridge import archive_rows, import_rows, period_bounds, register_archive_tariffs


@dataclass(frozen=True)
class PreparedMonthly:
    resource: str
    unit: str
    current_dates: tuple[date, date]
    reference_dates: tuple[date, date]
    current_window: tuple[datetime, datetime]
    reference_window: tuple[datetime, datetime]
    normalize_daily: bool
    meters: tuple[RegisteredMeter, ...]
    records: tuple[tuple[str, datetime, Decimal, str, None], ...]
    reason: str | None

    @property
    def meter_ids(self) -> tuple[str, ...]:
        return tuple(entry.meter.id for entry in self.meters)


def _month_days(start: date, end: date, *, allow_multiple_months: bool) -> int:
    months = (end.year - start.year) * 12 + end.month - start.month
    if (
        start.day != 1 or end.day != 1
        or not 1 <= months <= (12 if allow_multiple_months else 1)
    ):
        if allow_multiple_months:
            raise ValueError("Каждый период должен охватывать от одного до двенадцати полных местных календарных месяцев.")
        raise ValueError("monthly mode requires a full local calendar month for each period")
    return (end - start).days


def _primary_meters(archive, office, resource, unit, windows):
    result = []
    filters = {"office_id": {office.id}, "resource": {resource}, "aggregation_role": {"primary"}}
    for row in archive_rows(archive, "meters", filters=filters):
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
    filters = {"meter_id": meter_ids, "status": {"confirmed"}}
    for row in archive_rows(archive, "readings", filters=filters):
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


def monthly_archive_estimate(archive, office, *, resource, start, end, reference_start,
                             reference_end, normalize_daily):
    """Read modeled monthly charges separately from the cumulative registers."""
    if not archive.has_table("charges") or not archive.applicable(resource, [office]):
        return None

    periods = ((start, end), (reference_start, reference_end))
    months = {month for left, right in periods for month in archive_months(left, right)}
    filters = {"office_id": {office.id}, "resource": {resource}, "period_start": months}
    rows = {row["period_start"]: row for row in archive_rows(archive, "charges", filters=filters)}

    def totals(left, right):
        quantity = charge = Decimal(0)
        charge_known = True
        while left < right:
            following = date(left.year + (left.month == 12), left.month % 12 + 1, 1)
            row = rows.get(left.isoformat())
            if not row or row["period_end"] != following.isoformat() or not row["quantity"]:
                return {"quantity": None, "variable_charge_rub": None}
            quantity += Decimal(row["quantity"])
            if row["amount_gross"]:
                charge += Decimal(row["amount_gross"])
            else:
                charge_known = False
            left = following
        return {"quantity": quantity, "variable_charge_rub": charge if charge_known else None}

    current, reference = (totals(left, right) for left, right in periods)
    if current["quantity"] is None and reference["quantity"] is None:
        return None
    days, ref_days = ((right - left).days if normalize_daily else 1 for left, right in periods)
    unit = archive.resources[resource]
    return {
        "source": "synthetic_monthly_charges",
        "current": current,
        "reference": reference,
        "comparison": {
            "daily_normalized": normalize_daily,
            "quantity_unit": f"{unit}/day" if normalize_daily else unit,
            "quantity": _difference(current["quantity"], reference["quantity"], days, ref_days),
            "cost_unit": "RUB/day" if normalize_daily else "RUB",
            "variable_charge_rub": _difference(current["variable_charge_rub"], reference["variable_charge_rub"], days, ref_days),
            "tax_basis_matches": None,
        },
    }


def prepare_monthly(
    store: ResourceStore,
    archive: DemoArchive,
    office: Office,
    *,
    resource: str,
    start: date,
    end: date,
    reference_start: date,
    reference_end: date,
    normalize_daily: bool = False,
    allow_multiple_months: bool = False,
) -> PreparedMonthly:
    """Register the comparison scope without importing any archive readings."""
    days = _month_days(start, end, allow_multiple_months=allow_multiple_months)
    ref_days = _month_days(reference_start, reference_end, allow_multiple_months=allow_multiple_months)
    if not normalize_daily and days != ref_days:
        raise ValueError("monthly comparison requires equal day counts or explicit daily normalization")
    current_window = period_bounds(office, start, end)
    reference_window = period_bounds(office, reference_start, reference_end)
    windows = (current_window, reference_window)

    applicable = office.id in archive.applicable(resource, [office])
    unit = archive.resources[resource]
    meters = tuple(_primary_meters(archive, office, resource, unit, windows)) if applicable else ()
    reason = None
    if not applicable:
        reason = "resource_not_applicable"
    elif not meters:
        reason = "no_primary_cumulative_meter"
    records = ()
    if meters:
        records = tuple(_readings(archive, {entry.meter.id for entry in meters}, windows))
        for entry in meters:
            store.register_meter(entry)
        register_archive_tariffs(store, archive, office, resource)
    return PreparedMonthly(
        resource, unit, (start, end), (reference_start, reference_end),
        current_window, reference_window, normalize_daily, meters, records, reason,
    )


def report_monthly(
    store: ResourceStore,
    archive: DemoArchive,
    office: Office,
    prepared: PreparedMonthly,
    *,
    imported: dict | None,
    uploaded: bool = False,
) -> dict:
    """Compare periods from confirmed ledger readings and identify their origin."""
    unit = prepared.unit
    normalize_daily = prepared.normalize_daily
    evidence = archive.evidence()
    source = {
        **evidence,
        "readings": "uploaded_cumulative_registers" if uploaded else "synthetic_cumulative_registers",
        "tariffs": "synthetic_variable_tariffs",
    }
    if uploaded:
        source["archive_data_origin"] = evidence["data_origin"]
        source["data_origin"] = "uploaded_unverified"

    result = {
        "status": "unavailable",
        "mode": "monthly",
        "office_id": office.id,
        "resource": prepared.resource,
        "unit": unit,
        "currency": "RUB",
        "timezone": office.timezone,
        "source": source,
        "import": imported,
        "current": None,
        "reference": None,
        "comparison": None,
        "diagnosis": {"status": "unavailable", "reason": "monthly_totals_do_not_resolve_closed_hours"},
        "recommendations": [],
    }
    if prepared.reason is not None:
        return {**result, "reason": prepared.reason}

    boundaries = defaultdict(set)
    for entry in prepared.meters:
        boundaries[entry.meter.id].update(
            datetime.fromisoformat(row["measured_at"])
            for row in store.readings(entry.meter.id, confirmed_only=True)
        )
    current = _report(
        store, archive, office, prepared.meters, prepared.current_window, prepared.current_dates, boundaries,
    )
    reference = _report(
        store, archive, office, prepared.meters, prepared.reference_window, prepared.reference_dates, boundaries,
    )

    days = (prepared.current_dates[1] - prepared.current_dates[0]).days
    ref_days = (prepared.reference_dates[1] - prepared.reference_dates[0]).days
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
    database: Database | None = None,
) -> dict:
    """Import the bundled sample and compare complete calendar months."""
    with ResourceStore.temporary(database) as store:
        prepared = prepare_monthly(
            store, archive, office, resource=resource, start=start, end=end,
            reference_start=reference_start, reference_end=reference_end,
            normalize_daily=normalize_daily, allow_multiple_months=True,
        )
        imported = import_rows(store, office.id, prepared.records) if prepared.reason is None else None
        return report_monthly(store, archive, office, prepared, imported=imported)


def archive_receipt_snapshot(archive, office, resource, start, end, *, database):
    """Price a receipt against isolated synthetic archive readings."""
    if not archive.start <= start < end <= archive.end or (end - start).days > 366:
        raise ValueError("Выберите период в пределах демоархива, не более 366 дней.")
    if office.id not in archive.applicable(resource, [office]):
        raise ValueError("Выбранный ресурс недоступен для этого отделения.")
    window = period_bounds(office, start, end)
    meters = _primary_meters(archive, office, resource, archive.resources[resource], (window,))
    if not meters:
        raise ValueError("Для выбранного ресурса и периода нет основного прибора.")
    with ResourceStore.temporary(database) as store:
        for entry in meters:
            store.register_meter(entry)
        register_archive_tariffs(store, archive, office, resource)
        import_rows(store, office.id, _readings(archive, {entry.meter.id for entry in meters}, (window,)))
        snapshot = charge_snapshot(store, office_id=office.id, region_id=office.region_id,
                                   start=window[0], end=window[1], timezone_name=office.timezone)
        evidence = archive.evidence()
        source = {key: evidence[key] for key in ("dataset_id", "data_origin", "dataset_schema_version")}
        return {**snapshot, "source": source}
