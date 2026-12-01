"""Aggregate existing daily detector episodes for the infrastructure map."""

from collections import defaultdict
from datetime import timedelta

from backend.analytics.anomalies import MODEL_VERSION, analyze_anomalies, resource_anomaly_policy


WINDOW_DAYS = 30


def _totals(rows):
    costs = [row["estimated_cost_rub"] for row in rows if row["episode_count"]]
    comparable = sum(row["comparable_days"] for row in rows)
    return {
        "applicable_offices": sum(row["applicable"] for row in rows),
        "assessed_offices": sum(row["comparable_days"] > 0 for row in rows),
        "comparable_days": comparable,
        "eligible_days": sum(row["eligible_days"] for row in rows),
        "episode_count": sum(row["episode_count"] for row in rows),
        "excess": sum(row["excess"] for row in rows if row["excess"] is not None) if comparable else None,
        "estimated_cost_rub": sum(costs) if comparable and all(cost is not None for cost in costs) else None,
    }


def overuse_layer(archive, points, resource, day):
    end = min(archive.end, day + timedelta(days=1))
    start = max(archive.start, end - timedelta(days=WINDOW_DAYS))
    policy = resource_anomaly_policy(resource)
    history = max(archive.start, start - timedelta(days=policy.max_history_days))
    offices = [archive.offices[point["id"]] for point in points]
    applicable = archive.applicable(resource, offices)
    series = defaultdict(list)
    for row in archive.daily(resource, offices, history, end):
        series[row.office_id].append(row)

    exclusions = archive.known_incident_dates(applicable, history, start)
    grouped = defaultdict(list)
    rows = {}
    for point in points:
        office_id = point["id"]
        eligible = office_id in applicable
        analysis = (analyze_anomalies(series[office_id], start, end, policy=policy,
                                      excluded_training_dates=exclusions.get(office_id, ())) if eligible else None)
        comparable = sum(row["observed"] is not None and row["confidence"] == "validated_historical"
                         for row in analysis["days"]) if analysis else 0
        episodes = analysis["episodes"] if analysis else ()
        costs = [episode["estimated_cost_rub"] for episode in episodes]
        row = {
            "applicable": eligible,
            "comparable_days": comparable,
            "eligible_days": (end - start).days if eligible else 0,
            "episode_count": len(episodes),
            "excess": sum(episode["excess"] for episode in episodes) if comparable else None,
            "estimated_cost_rub": sum(costs) if comparable and all(cost is not None for cost in costs) else None,
        }
        rows[office_id] = row
        grouped[point["region_id"]].append(row)

    return {"resource": resource, "unit": archive.resources[resource], "start": start, "end_exclusive": end,
            "model_version": MODEL_VERSION, "offices": rows,
            "regions": {region: _totals(items) for region, items in grouped.items()},
            "summary": _totals(list(rows.values()))}
