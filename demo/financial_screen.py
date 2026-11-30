"""Aggregate detector costs and verified work assessments for one resource."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from backend.analytics.anomalies import AnomalyPolicy, MODEL_VERSION, analyze_anomalies


_ZERO = Decimal(0)


def _amount(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def _assessment_candidates(assessments, scoped_ids, resource, start, end):
    candidates = defaultdict(list)
    seen = set()
    for assessment in assessments:
        office_id = assessment.get("office_id")
        work_id = assessment.get("work_id")
        if (
            office_id not in scoped_ids or assessment.get("resource") != resource
            or not work_id or work_id in seen or assessment.get("status") != "assessed"
            or assessment.get("source") != "approved_import"
        ):
            continue
        try:
            left = date.fromisoformat(str(assessment["start"]))
            right = date.fromisoformat(str(assessment["end"]))
        except (KeyError, ValueError):
            continue
        amount = _amount(assessment.get("variable_savings_rub"))
        if amount is None or not start <= left < right <= end:
            continue
        seen.add(work_id)
        candidates[office_id].append((left, right, assessment, amount))
    return candidates


def _without_overlaps(candidates):
    ordered = sorted(candidates, key=lambda item: (item[0], item[1], item[2]["work_id"]))
    accepted = []
    group = []
    group_end = date.min
    for item in ordered:
        left, right = item[:2]
        if left >= group_end:
            if len(group) == 1:
                accepted.extend(group)
            group = []
        group.append(item)
        group_end = max(group_end, right)
    if len(group) == 1:
        accepted.extend(group)
    return accepted


def _office_cost(analysis, days):
    episodes = [
        {**episode, "baseline": analysis["training"], "validation": analysis["validation"]}
        for episode in analysis["episodes"]
    ] if analysis else []
    priced = [episode["estimated_cost_rub"] for episode in episodes if episode["estimated_cost_rub"] is not None]
    model_cost_known = sum(priced, _ZERO)
    comparable = sum(
        day["observed"] is not None and day["confidence"] == "validated_historical"
        for day in analysis["days"]
    ) if analysis else 0
    complete = comparable == days and len(priced) == len(episodes)
    return {
        "applicable": analysis is not None,
        "comparable_days": comparable,
        "eligible_days": days if analysis is not None else 0,
        "episodes": episodes,
        "model_cost_rub": model_cost_known if complete else None,
        "model_cost_known_rub": model_cost_known,
    }


def calculate_archive_costs(archive, office_ids, resource, start, end):
    policy = AnomalyPolicy()
    history = max(archive.start, start - timedelta(days=policy.max_history_days))
    offices = [archive.offices[office_id] for office_id in office_ids]
    applicable = archive.applicable(resource, offices)
    series = defaultdict(list)
    for row in archive.daily(resource, offices, history, end):
        series[row.office_id].append(row)
    costs = {}
    for office_id in office_ids:
        analysis = analyze_anomalies(series[office_id], start, end, policy=policy) if office_id in applicable else None
        costs[office_id] = _office_cost(analysis, (end - start).days)
    return costs


def build_financial_screen(archive, points, resource, start, end, assessments, *, load_costs=None):
    if resource not in archive.resources or not archive.start <= start < end <= archive.end or (end - start).days > 366:
        raise ValueError("Выберите доступный ресурс и период в пределах архива.")
    scoped = {point["id"]: point for point in points if point["id"] in archive.offices}
    cost_args = (tuple(sorted(scoped)), resource, start, end)
    costs = load_costs(*cost_args) if load_costs else calculate_archive_costs(archive, *cost_args)
    candidates = _assessment_candidates(assessments, scoped, resource, start, end)
    rows = []
    for office_id, point in scoped.items():
        accepted = _without_overlaps(candidates[office_id])
        rows.append({
            **costs[office_id],
            "id": office_id,
            "name": point.get("name", office_id),
            "assessments": [item[2] for item in accepted],
            "excluded_overlapping_assessments": len(candidates[office_id]) - len(accepted),
            "assessed_savings_rub": sum((item[3] for item in accepted), _ZERO) if accepted else None,
        })

    model_rows = [row for row in rows if row["applicable"]]
    complete = bool(model_rows) and all(row["model_cost_rub"] is not None for row in model_rows)
    known_cost = sum((row["model_cost_known_rub"] for row in model_rows), _ZERO)
    savings = [row["assessed_savings_rub"] for row in rows if row["assessed_savings_rub"] is not None]
    return {
        "resource": resource,
        "unit": archive.resources[resource],
        "period": {"start": start, "end_exclusive": end},
        "source": archive.evidence(),
        "model_version": MODEL_VERSION,
        "offices": rows,
        "summary": {
            "model_cost_rub": known_cost if complete else None,
            "model_cost_known_rub": known_cost,
            "assessed_savings_rub": sum(savings, _ZERO) if savings else None,
            "assessed_works": sum(len(row["assessments"]) for row in rows),
            "comparable_days": sum(row["comparable_days"] for row in rows),
            "eligible_days": sum(row["eligible_days"] for row in rows),
            "unpriced_or_unassessed_offices": sum(row["model_cost_rub"] is None for row in model_rows),
            "excluded_overlapping_assessments": sum(row["excluded_overlapping_assessments"] for row in rows),
        },
    }
