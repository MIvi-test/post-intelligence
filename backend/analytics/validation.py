"""Evaluate detector output against held-out synthetic scenario labels."""

from collections import defaultdict
from datetime import date, timedelta

from backend.analytics.anomalies import AnomalyPolicy, analyze_anomalies
from backend.analytics.night import detect_night_overuse


_DAILY_SCENARIOS = {
    "night_load": ("electricity",),
    "hvac_degradation": ("electricity",),
    "water_leak": ("water",),
    "cold_wave_control": ("electricity", "heat", "gas"),
    "cold_wave_failures": ("electricity", "heat", "gas"),
    "temporary_closure": ("electricity",),
    "meter_replacement": ("electricity",),
    "led_upgrade": ("electricity",),
    "tariff_change": ("electricity",),
}


def _quarter(day):
    month = (day.month - 1) // 3 * 3 + 1
    start = date(day.year, month, 1)
    end = date(day.year + 1, 1, 1) if month == 10 else date(day.year, month + 3, 1)
    return start, end


def comparable_daily_day(day):
    """Whether the daily episode rule can assess this observation."""
    return (day["confidence"] == "validated_historical" and day["observed"] is not None
            and day["expected"] is not None
            and (day["relative"] is not None or day["observed"] == day["expected"] == 0))


def _case(row, resource, method, start, end, comparable, episodes):
    matching = [{"start": left, "end_exclusive": right} for left, right in episodes if left < end and right > start]
    expects_alert = row["detection_expected"] == "yes"
    if matching:
        status = "detected" if expects_alert else "false_alert"
    elif comparable < (end - start).days:
        status = "insufficient_coverage"
    else:
        status = "missed" if expects_alert else "no_alert"
    return {"scenario": row["scenario_id"], "office_id": row["office_id"], "resource": resource,
            "method": method, "start": start, "end_exclusive": end, "expected_alert": expects_alert,
            "comparable_days": comparable, "status": status, "episodes": matching}


def validate_detectors(archive, *, control_year=None):
    labels = list(archive.ground_truth())
    if not labels:
        raise ValueError("ground_truth.csv with scenario labels is required")
    groups = defaultdict(list)
    cases, skipped = [], []
    policy = AnomalyPolicy()
    last = archive.end - timedelta(days=1)
    if control_year is not None:
        last = date(control_year, last.month, min(last.day, 28))
    control_start, control_end = _quarter(last)
    if control_start >= archive.end or control_end <= archive.start:
        raise ValueError("clean control period is outside the archive")
    for row in labels:
        scenario, office_id = row["scenario_id"], row["office_id"]
        clean = scenario == "clean_control"
        start = date.fromisoformat(row["start_date"])
        end = date.fromisoformat(row["end_date_exclusive"])
        eval_start, eval_end = (control_start, control_end) if clean else _quarter(start)
        if not clean:
            eval_end = max(eval_end, end)
        eval_start = max(eval_start, archive.start)
        eval_end = min(eval_end, archive.end)
        if clean:
            start, end = max(start, eval_start), min(end, eval_end)
        if not eval_start <= start < end <= eval_end:
            skipped.append({"scenario": scenario, "office_id": office_id, "reason": "outside_archive_coverage"})
            continue
        resources = archive.resources if clean else _DAILY_SCENARIOS.get(scenario)
        if not resources:
            skipped.append({"scenario": scenario, "office_id": office_id, "reason": "outside_consumption_detection"})
            continue
        for resource in resources:
            if (office_id, resource) in archive.applicability:
                groups[resource, eval_start, eval_end].append((row, start, end))
        if scenario == "night_load" or clean:
            office = archive.offices[office_id]
            hourly = archive.hourly(office, start - timedelta(days=42), end)
            report = detect_night_overuse(hourly, office_id=office_id, timezone_name=office.timezone,
                                         start=start, end=end, lookback_days=42)
            count = sum(day.status in ("normal", "elevated") for day in report["days"])
            episodes = [(item.start, item.end_exclusive) for item in report["episodes"]]
            cases.append(_case(row, "electricity", "hourly_closed", start, end, count, episodes))

    for (resource, eval_start, eval_end), targets in sorted(groups.items()):
        offices = [archive.offices[key] for key in sorted({row["office_id"] for row, _, _ in targets})]
        series = defaultdict(list)
        history_start = max(archive.start, eval_start - timedelta(days=policy.max_history_days))
        for item in archive.daily(resource, offices, history_start, eval_end):
            series[item.office_id].append(item)
        for row, start, end in targets:
            report = analyze_anomalies(series[row["office_id"]], eval_start, eval_end, policy=policy)
            count = sum(start <= day["day"] < end and comparable_daily_day(day) for day in report["days"])
            episodes = [(item["start"], item["end"]) for item in report["episodes"]]
            cases.append(_case(row, resource, "daily", start, end, count, episodes))

    totals = defaultdict(lambda: defaultdict(int))
    for case in cases:
        totals[case["method"], case["resource"]][case["status"]] += 1
    summary = [{"method": method, "resource": resource, "outcomes": dict(counts)}
               for (method, resource), counts in sorted(totals.items())]
    return {"control_period": {"start": max(control_start, archive.start), "end_exclusive": min(control_end, archive.end)},
            "labeled_rows": len(labels), "summary": summary, "cases": cases, "out_of_scope": skipped}
