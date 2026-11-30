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
    for row in archive_rows(archive, "charges"):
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
