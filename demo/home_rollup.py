"""Summarize modeled archive charges without treating missing months as zero."""

from datetime import date
from decimal import Decimal

from demo.workflow_bridge import archive_rows


def archive_months(start, end):
    while start < end:
        yield start.isoformat()
        start = date(start.year + (start.month == 12), start.month % 12 + 1, 1)


def charge_rollup(archive, office_ids, resources, start, end):
    if start.day != 1 or end.day != 1 or start >= end or (end - start).days > 366:
        raise ValueError("Выберите период из полных месяцев продолжительностью до года.")
    boundaries = [*archive_months(start, end), end.isoformat()]
    months = dict(zip(boundaries, boundaries[1:]))
    expected = {(office_id, resource) for office_id, resource in archive.applicability
                if office_id in office_ids and resource in resources}
    amounts = {}
    filters = {"period_start": set(months), "office_id": office_ids, "resource": resources}
    for row in archive_rows(archive, "charges", filters=filters):
        key = (row["office_id"], row["resource"])
        month = row["period_start"]
        if key in expected and month in months and months[month] == row["period_end"] and row["amount_gross"]:
            record = (*key, month)
            if record in amounts:
                raise ValueError("В архиве повторяется начисление за один ресурс и месяц.")
            amounts[record] = Decimal(row["amount_gross"])

    def totals(rows, eligible):
        known = sum(rows, Decimal(0)) if rows else None
        return {"amount_rub": known if eligible and len(rows) == eligible else None,
                "known_rub": known, "covered": len(rows), "eligible": eligible}

    return {**totals(list(amounts.values()), len(expected) * len(months)),
            "by_resource": {
                resource: totals([amount for (_, name, _), amount in amounts.items() if name == resource],
                                 sum(name == resource for _, name in expected) * len(months))
                for resource in sorted(resources)
            }}


def working_charges(store, offices, resources, start, end):
    """Report working ledger charges separately from synthetic archive amounts."""
    from demo.office_energy import period_date
    from backend.resources.service import charge_snapshot

    if not offices:
        return None
    by_resource = {resource: [] for resource in sorted(resources)}
    for office in offices:
        left, right = (period_date(day.isoformat(), office) for day in (start, end))
        active = {entry.meter.resource for entry in store.meters(office["id"])
                  if entry.include_in_total and entry.meter.resource in resources
                  and entry.meter.installed_at < right
                  and (entry.meter.removed_at is None or entry.meter.removed_at > left)}
        if not active:
            continue
        snapshot = charge_snapshot(store, office_id=office["id"], region_id=office["region_id"],
                                   start=left, end=right, timezone_name=office["timezone"])
        for row in snapshot["resources"]:
            if row["resource"] in active:
                by_resource[row["resource"]].append(row)

    def totals(rows):
        priced = [row for row in rows if row["variable_charge_rub"] is not None]
        tax_bases = {piece["vat_included"] for row in priced for piece in row["pieces"]}
        known = (sum((Decimal(row["variable_charge_rub"]) for row in priced), Decimal(0))
                 if priced and len(tax_bases) == 1 else None)
        return {"amount_rub": known if len(priced) == len(rows) else None,
                "known_rub": known, "covered": len(priced), "eligible": len(rows),
                "tax_basis_conflict": len(tax_bases) > 1}

    return {**totals([row for rows in by_resource.values() for row in rows]),
            "by_resource": {resource: totals(rows) for resource, rows in by_resource.items()}}


def charge_drivers(archive, office_ids, resource, start, end, reference_start):
    """Decompose the signed charge change across paired archive office-month rows."""
    if list(archive_months(start, end)) != [start.isoformat()]:
        return None
    periods = {reference_start.isoformat(): start.isoformat(), start.isoformat(): end.isoformat()}
    filters = {"period_start": set(periods), "office_id": office_ids, "resource": {resource}}
    readings = {}
    for row in archive_rows(archive, "charges", filters=filters):
        month = row["period_start"]
        if periods.get(month) != row["period_end"] or not row["amount_gross"] or not row["quantity"]:
            continue
        key = row["office_id"], month
        if key in readings:
            raise ValueError("В архиве повторяется начисление за один ресурс и месяц.")
        tariff = archive.rates.get(row["tariff_id"], {})
        readings[key] = Decimal(row["quantity"]), Decimal(row["amount_gross"]), tariff.get("vat_mode")
    volume = price = Decimal(0)
    eligible = archive.applicable(resource, [archive.offices[key] for key in office_ids])
    paired = 0
    for office_id in eligible:
        previous = readings.get((office_id, reference_start.isoformat()))
        current = readings.get((office_id, start.isoformat()))
        if not previous or not current:
            continue
        prior_quantity, prior_amount, prior_tax = previous
        quantity, amount, tax = current
        if prior_quantity <= 0 or quantity < 0 or not tax or tax != prior_tax:
            continue
        volume_effect = (quantity - prior_quantity) * (prior_amount / prior_quantity)
        volume += volume_effect
        price += (amount - prior_amount) - volume_effect
        paired += 1
    return {"paired": paired, "eligible": len(eligible), "volume_rub": volume if paired else None,
            "price_rub": price if paired else None}
