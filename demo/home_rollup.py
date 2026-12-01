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
