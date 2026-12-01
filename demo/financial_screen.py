"""Aggregate detector costs and verified work assessments for one resource."""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from statistics import median

from backend.analytics.anomalies import MODEL_VERSION, _usable, analyze_anomalies, resource_anomaly_policy
from backend.analytics.night import detect_night_overuse, night_episode_dates
from backend.analytics.validation import comparable_daily_day
from demo.savings_portfolio_data import archive_portfolio_candidates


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
        if not start <= left < right <= end:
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


def _savings_total(assessments, archive):
    totals = defaultdict(lambda: _ZERO)
    unknown = 0
    for _, _, assessment, amount in assessments:
        detail = assessment.get("source_detail") or {}
        basis = detail.get("current_tax_basis")
        # Older frozen assessments contain the tariff ID, but not its tax basis.
        if basis is None:
            ids = detail.get("current_tariff_ids") or []
            tariff = getattr(archive, "rates", {}).get(ids[0], {}) if len(ids) == 1 else {}
            basis = tariff.get("vat_mode")
        if amount is None or basis not in {"gross", "gross_assumed", "net"}:
            unknown += 1
        else:
            totals[basis] += amount
    known = next(iter(totals.values())) if len(totals) == 1 else None
    return {
        "assessed_savings_rub": known if assessments and not unknown and len(totals) == 1 else None,
        "assessed_savings_known_rub": known,
        "assessed_savings_by_tax_basis": dict(totals),
        "unpriced_assessments": unknown,
    }


def _office_cost(analysis, days):
    episodes = [
        {**episode, "baseline": analysis["training"], "validation": analysis["validation"]}
        for episode in analysis["episodes"]
    ] if analysis else []
    priced = [episode["estimated_cost_rub"] for episode in episodes if episode["estimated_cost_rub"] is not None]
    model_cost_known = sum(priced, _ZERO)
    comparable = sum(comparable_daily_day(day) for day in analysis["days"]) if analysis else 0
    complete = comparable == days and len(priced) == len(episodes)
    return {
        "applicable": analysis is not None,
        "comparable_days": comparable,
        "eligible_days": days if analysis is not None else 0,
        "episodes": episodes,
        "potential_loss_episodes": analysis.get("loss_categories", {}).get("potential", []) if analysis else [],
        "chronic_inefficiency_episodes": analysis.get("loss_categories", {}).get("chronic", []) if analysis else [],
        "model_cost_rub": model_cost_known if complete else None,
        "model_cost_known_rub": model_cost_known,
    }


def _peer_benchmarks(archive, series, resource, start):
    groups = defaultdict(list)
    targets = {}
    for office_id, observations in series.items():
        office = archive.offices[office_id]
        for row in observations:
            if row.day < start or not _usable(row) or row.open_hours is None:
                continue
            if resource in {"water", "sewer"}:
                scale = Decimal(row.visitors + 20) if row.visitors is not None else None
            else:
                scale = office.heated_area_m2 if resource in {"heat", "gas"} else office.area_m2
            if not scale:
                continue
            key = (row.day, office.region_id, office.kind, office.heating,
                   int(row.open_hours // 2), int(row.hdd // 3) if row.hdd is not None else None,
                   int(row.cdd // 3) if row.cdd is not None else None)
            groups[key].append((office_id, row.quantity / scale))
            targets[(office_id, row.day)] = (key, scale)
    benchmarks = defaultdict(dict)
    for (office_id, day), (key, scale) in targets.items():
        peers = [intensity for peer, intensity in groups[key] if peer != office_id]
        if len(peers) >= 5:
            benchmarks[office_id][day] = median(peers) * scale
    return benchmarks


def _night_signals(archive, offices, start, end, exclusions):
    history = max(archive.start, start - timedelta(days=42))
    series = defaultdict(list)
    for row in archive.hourly_for_offices(offices, history, end):
        if row.day not in exclusions.get(row.office_id, ()):
            series[row.office_id].append(row)
    result = {}
    for office in offices:
        if office.id in series:
            result[office.id] = night_episode_dates(detect_night_overuse(
                series.pop(office.id), office_id=office.id, timezone_name=office.timezone, start=start, end=end,
            ))
    return result


def calculate_archive_costs(archive, office_ids, resource, start, end):
    policy = resource_anomaly_policy(resource)
    history = max(archive.start, start - timedelta(days=policy.max_history_days))
    offices = [archive.offices[office_id] for office_id in office_ids]
    applicable = archive.applicable(resource, offices)
    series = defaultdict(list)
    for row in archive.daily(resource, offices, history, end):
        series[row.office_id].append(row)
    benchmarks = _peer_benchmarks(archive, series, resource, start)
    load_exclusions = getattr(archive, "known_incident_dates", None)
    exclusions = load_exclusions(applicable, history, start) if callable(load_exclusions) else {}
    night_signals = (_night_signals(archive, [archive.offices[key] for key in sorted(applicable)],
                                    start, end, exclusions)
                     if resource == "electricity" and hasattr(archive, "hourly_for_offices")
                     and archive.has_table("electricity_hourly") else {})
    costs = {}
    for office_id in office_ids:
        rows = series[office_id]
        analysis = (analyze_anomalies(rows, start, end, policy=policy,
                                     peer_expectations=benchmarks[office_id], excluded_training_dates=exclusions.get(office_id, ()),
                                     night_evidence_dates=night_signals.get(office_id, ()))
                    if office_id in applicable else None)
        cost = _office_cost(analysis, (end - start).days)
        prices = [row.variable_cost for row in rows if row.day >= start and _usable(row)
                  and row.variable_cost is not None]
        cost["expenses_rub"] = sum(prices, _ZERO) if len(prices) == cost["eligible_days"] and prices else None
        cost["peer_comparable_days"] = sum(
            expected > 0 for expected in benchmarks[office_id].values()
        )
        costs[office_id] = cost
    return costs


def assessment_status(rows):
    applicable = [row for row in rows if row["applicable"]]
    missing = [row["id"] for row in applicable if row["model_cost_rub"] is None]
    known = [
        row["model_cost_known_rub"] for row in applicable
        if row["model_cost_rub"] is not None
        or any(episode.get("estimated_cost_rub") is not None for episode in row["episodes"])
        or (not row["episodes"] and row["comparable_days"] > 0)
    ]
    subtotal = sum(known, _ZERO) if known else None
    status = ("not_applicable" if not applicable else
              "complete" if not missing else "partial" if subtotal is not None else "unavailable")
    eligible = sum(row["eligible_days"] for row in applicable)
    comparable = sum(row["comparable_days"] for row in applicable)
    return {
        "status": status, "total_rub": subtotal if status == "complete" else None,
        "known_subtotal_rub": subtotal, "applicable_days": eligible,
        "comparable_days": comparable, "missing_offices": sorted(missing),
        "coverage": Decimal(comparable) / eligible if eligible else None,
    }


FINANCIAL_RESOURCES = ("electricity", "heat", "water", "gas")


def _aggregate_resources(archive, points, start, end, assessments, load_costs):
    reports = {
        resource: build_financial_screen(archive, points, resource, start, end, assessments, load_costs=load_costs)
        for resource in FINANCIAL_RESOURCES if resource in archive.resources
    }
    rows = [{**office, "resource": resource, "unit": report["unit"]}
            for resource, report in reports.items() for office in report["offices"] if office["applicable"] or office["assessments"]]
    overview = assessment_status(rows)
    applicable = [report["summary"] for report in reports.values() if report["summary"]["eligible_days"]]

    def total(field, *, complete=False):
        values = [summary.get(field) for summary in applicable]
        if complete and any(value is None for value in values):
            return None
        known = [value for value in values if value is not None]
        return sum(known, _ZERO) if known else None

    accepted = []
    for office in rows:
        accepted.extend((None, None, item, _amount(item.get("variable_savings_rub"))) for item in office["assessments"])
    expense = total("expenses_rub", complete=True)
    full_cost = overview["total_rub"]
    breakdown = {}
    for dimension in ("regions", "signals"):
        amounts = defaultdict(lambda: _ZERO)
        for report in reports.values():
            for key, amount in report["distribution"][dimension].items():
                amounts[key] += amount
        breakdown[dimension] = dict(amounts)
    return {
        "resource": "all", "unit": None, "period": {"start": start, "end_exclusive": end},
        "source": archive.evidence(), "model_version": MODEL_VERSION, "calculated_at": datetime.now(timezone.utc),
        "scope": {"office_ids": sorted({point["id"] for point in points if point["id"] in archive.offices})},
        "offices": rows, "assessment": overview, "distribution": breakdown,
        "by_resource": {resource: report["summary"] for resource, report in reports.items()},
        "summary": {
            "model_cost_rub": full_cost, "model_cost_known_rub": overview["known_subtotal_rub"],
            "expenses_rub": expense, "loss_share": full_cost / expense if full_cost is not None and expense else None,
            "known_loss_share": overview["known_subtotal_rub"] / expense
            if overview["known_subtotal_rub"] is not None and expense else None,
            "modernization_annual_potential_rub": total("modernization_annual_potential_rub"),
            "potential_losses_known_rub": total("potential_losses_known_rub"),
            "chronic_losses_known_rub": total("chronic_losses_known_rub"),
            **_savings_total(accepted, archive),
            "assessed_works": len(accepted),
            "comparable_days": overview["comparable_days"], "eligible_days": overview["applicable_days"],
            "peer_comparable_days": sum(row.get("peer_comparable_days", 0) for row in rows),
            "unpriced_or_unassessed_offices": len(set(overview["missing_offices"])),
            "excluded_overlapping_assessments": sum(
                report["summary"]["excluded_overlapping_assessments"] for report in reports.values()
            ),
        },
    }


def build_financial_screen(archive, points, resource, start, end, assessments, *, load_costs=None):
    if ((resource != "all" and resource not in archive.resources)
            or not archive.start <= start < end <= archive.end or (end - start).days > 366):
        raise ValueError("Выберите доступный ресурс и период в пределах архива.")
    if resource == "all":
        return _aggregate_resources(archive, list(points), start, end, list(assessments), load_costs)
    scoped = {point["id"]: point for point in points if point["id"] in archive.offices}
    cost_args = (tuple(sorted(scoped)), resource, start, end)
    costs = load_costs(*cost_args) if load_costs else calculate_archive_costs(archive, *cost_args)
    candidates = _assessment_candidates(assessments, scoped, resource, start, end)
    measures = {}
    if hasattr(archive, "has_table"):
        applicable_ids = {office_id for office_id, cost in costs.items() if cost["applicable"]}
        for item in archive_portfolio_candidates(archive, applicable_ids):
            if item["resource"] == resource:
                key = item["office_id"], item["overlap_key"]
                amount = item["annual_net_savings_rub"]
                measures[key] = max(measures.get(key, amount), amount)
    rows = []
    all_accepted = []
    for office_id, point in scoped.items():
        accepted = _without_overlaps(candidates[office_id])
        all_accepted.extend(accepted)
        rows.append({
            **costs[office_id],
            "id": office_id,
            "name": point.get("name", office_id),
            "region_id": point.get("region_id"),
            "assessments": [item[2] for item in accepted],
            "excluded_overlapping_assessments": len(candidates[office_id]) - len(accepted),
            **_savings_total(accepted, archive),
        })

    for row in rows:
        row["assessment"] = assessment_status([row])

    def rank(office):
        amount = office["assessment"]["known_subtotal_rub"]
        return (amount is None, -(amount if amount is not None else _ZERO), office["id"])

    rows.sort(key=rank)
    model_rows = [row for row in rows if row["applicable"]]
    overview = assessment_status(rows)
    full_cost = overview["total_rub"]
    known_cost = overview["known_subtotal_rub"]
    expenses = [row.get("expenses_rub") for row in model_rows]
    expenses_total = sum(expenses, _ZERO) if expenses and all(value is not None for value in expenses) else None
    distribution = {"regions": defaultdict(lambda: _ZERO), "signals": defaultdict(lambda: _ZERO)}
    for row in model_rows:
        for episode in row["episodes"]:
            amount = episode["estimated_cost_rub"]
            if amount is None:
                continue
            distribution["regions"][row["region_id"] or "unknown"] += amount
            signal = "+".join(episode.get("evidence", ())) or "daily_threshold"
            distribution["signals"][signal] += amount
    category_totals = {}
    for category in ("potential_loss_episodes", "chronic_inefficiency_episodes"):
        amounts = [episode["estimated_cost_rub"] for row in model_rows for episode in row.get(category, ())]
        category_totals[category] = sum((amount for amount in amounts if amount is not None), _ZERO) if any(
            amount is not None for amount in amounts
        ) else None
    return {
        "resource": resource,
        "unit": archive.resources[resource],
        "period": {"start": start, "end_exclusive": end},
        "source": archive.evidence(),
        "model_version": MODEL_VERSION,
        "calculated_at": datetime.now(timezone.utc),
        "scope": {"office_ids": sorted(scoped)},
        "assessment": overview,
        "offices": rows,
        "distribution": {key: dict(values) for key, values in distribution.items()},
        "summary": {
            "model_cost_rub": full_cost,
            "expenses_rub": expenses_total,
            "loss_share": full_cost / expenses_total if full_cost is not None and expenses_total else None,
            "known_loss_share": overview["known_subtotal_rub"] / expenses_total
            if overview["known_subtotal_rub"] is not None and expenses_total else None,
            "modernization_annual_potential_rub": sum(measures.values(), _ZERO) if measures else None,
            "potential_losses_known_rub": category_totals["potential_loss_episodes"],
            "chronic_losses_known_rub": category_totals["chronic_inefficiency_episodes"],
            "model_cost_known_rub": known_cost,
            **_savings_total(all_accepted, archive),
            "assessed_works": sum(len(row["assessments"]) for row in rows),
            "comparable_days": sum(row["comparable_days"] for row in rows),
            "eligible_days": sum(row["eligible_days"] for row in rows),
            "peer_comparable_days": sum(row.get("peer_comparable_days", 0) for row in rows),
            "unpriced_or_unassessed_offices": sum(row["model_cost_rub"] is None for row in model_rows),
            "excluded_overlapping_assessments": sum(row["excluded_overlapping_assessments"] for row in rows),
        },
    }
