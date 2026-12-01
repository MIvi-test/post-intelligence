"""Feed fully observed local days from the working ledger to daily diagnostics."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from backend.analytics.anomalies import AnomalyPolicy, analyze_anomalies
from backend.analytics.model import Observation
from backend.resources.service import charge_snapshot
from demo.office_energy import period_date


def daily_observations(office, resource, series, start, end):
    zone = ZoneInfo(office["timezone"])
    by_day = defaultdict(list)
    for piece in series["pieces"]:
        left = datetime.fromisoformat(piece["start"])
        right = datetime.fromisoformat(piece["end"])
        day = left.astimezone(zone).date()
        if not piece["estimated"] and right <= period_date((day + timedelta(days=1)).isoformat(), office):
            by_day[day].append((left, right, piece))
    for day, pieces in sorted(by_day.items()):
        if not start <= day < end:
            continue
        cursor = period_date(day.isoformat(), office).astimezone(timezone.utc)
        day_end = period_date((day + timedelta(days=1)).isoformat(), office).astimezone(timezone.utc)
        ordered = sorted(pieces, key=lambda value: value[0])
        quantity = Decimal(0)
        rates = set()
        for left, right, piece in ordered:
            if left != cursor:
                break
            cursor = right
            quantity += Decimal(piece["quantity"])
            rates.add((piece["rate"], piece["tariff_id"], piece["tariff_version"]))
        else:
            if cursor == day_end:
                rate, tariff, _ = next(iter(rates)) if len(rates) == 1 else (None, None, None)
                unit_rate = Decimal(rate) if rate is not None else None
                yield Observation(office["id"], day, resource, series["unit"], quantity,
                                  quantity * unit_rate if unit_rate is not None else None,
                                  "confirmed", tariff, None, None, unit_rate=unit_rate)


def diagnose(store, office, resource, start, end):
    if not any(row.include_in_total and row.meter.resource == resource for row in store.meters(office["id"])):
        return {"analysis": {"status": "not_applicable"}, "recommendations": []}
    policy = AnomalyPolicy()
    history = start.fromordinal(max(1, start.toordinal() - policy.max_history_days))
    snapshot = charge_snapshot(store, office_id=office["id"], region_id=office["region_id"],
                               timezone_name=office["timezone"], start=period_date(history.isoformat(), office),
                               end=period_date(end.isoformat(), office))
    series = next(row for row in snapshot["resources"] if row["resource"] == resource)
    observations = list(daily_observations(office, resource, series, history, end))
    result = analyze_anomalies(observations, start, end, policy=policy)
    return {"analysis": result, "recommendations": [],
            "source": {"data_origin": "confirmed_ledger", "office_id": office["id"]},
            "observed_days": sum(start <= row.day < end for row in observations)}
