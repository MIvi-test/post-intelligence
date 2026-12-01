"""Isolated scenario comparison using the Simulation Engine Python contract."""

from collections import defaultdict
from copy import deepcopy
from datetime import date
from math import fsum, isfinite
from time import monotonic


MODEL_VERSION = "scenarios/1"
INPUT_FIELDS = frozenset({
    "planned", "other", "assets", "horizon_years", "working_days", "mu",
    "crews", "candidates", "crew_cost", "waiting_loss", "wait_limit_days",
    "quantile", "budget", "max_wait_breach",
})
DATA_FIELDS = frozenset({
    "offices", "weather", "resources", "tariffs", "closures", "outages",
    "replacements", "budget", "route", "events",
})
QUEUE_UNITS = {
    "rho": "ratio", "p_wait": "probability", "mean_wait": "workday",
    "mean_system": "workday", "lq": "jobs", "l": "jobs",
    "wait_breach": "probability", "wait_quantile": "workday",
}


class Cancelled(Exception):
    """Cooperative cancellation. The caller owns storage and state transitions."""


def _number(value, field, minimum=0, maximum=None):
    try:
        if (type(value) in (int, float) and isfinite(value)
                and value >= minimum and (maximum is None or value <= maximum)):
            return value
    except OverflowError:
        pass
    raise ValueError(f"{field}: number out of range")


def _integer(value, field, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field}: integer out of range")
    return value


def _record(value, field):
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError(f"{field}: expected a record with string keys")
    return value


def _list(value, field):
    if not isinstance(value, list):
        raise ValueError(f"{field}: expected a list")
    return value


def _name(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: expected a nonempty string")
    return value


def _day(value, field):
    try:
        parsed = date.fromisoformat(_name(value, field))
        if parsed.isoformat() == value:
            return parsed
    except ValueError:
        pass
    raise ValueError(f"{field}: expected YYYY-MM-DD")


def _known(mapping, allowed, field):
    unknown = mapping.keys() - allowed
    if unknown:
        raise ValueError(f"{field}.{min(unknown)}: unsupported field")


def _validate_inputs(inputs, max_years, max_nodes):
    _known(_record(inputs, "inputs"), INPUT_FIELDS, "inputs")
    missing = INPUT_FIELDS - inputs.keys()
    if missing:
        raise ValueError(f"inputs.{min(missing)}: required")
    horizon = _number(inputs["horizon_years"], "inputs.horizon_years", maximum=max_years)
    days = _number(inputs["working_days"], "inputs.working_days")
    if horizon == 0 and days:
        raise ValueError("inputs.working_days: must be zero for a zero horizon")
    for key in ("planned", "other", "crew_cost", "waiting_loss", "wait_limit_days"):
        _number(inputs[key], f"inputs.{key}")
    if not _number(inputs["mu"], "inputs.mu"):
        raise ValueError("inputs.mu: must be positive")
    if not 0 < _number(inputs["quantile"], "inputs.quantile") < 1:
        raise ValueError("inputs.quantile: expected an open probability interval")
    _integer(inputs["crews"], "inputs.crews")
    candidates = [_integer(value, "inputs.candidates") for value in _list(
        inputs["candidates"], "inputs.candidates"
    )]
    if len(candidates) != len(set(candidates)):
        raise ValueError("inputs.candidates: duplicate crew counts")
    for key, maximum in (("budget", None), ("max_wait_breach", 1)):
        if inputs[key] is not None:
            _number(inputs[key], f"inputs.{key}", maximum=maximum)
    assets = _list(inputs["assets"], "inputs.assets")
    if len(assets) > max_nodes:
        raise ValueError("inputs.assets: node limit exceeded")
    asset_ids = set()
    for index, asset in enumerate(assets):
        field = f"inputs.assets[{index}]"
        _record(asset, field)
        asset_id = _name(asset.get("id"), f"{field}.id")
        if asset_id in asset_ids:
            raise ValueError(f"{field}.id: duplicate asset")
        asset_ids.add(asset_id)
        _name(asset.get("office_id"), f"{field}.office_id")
        _number(asset.get("age_years"), f"{field}.age_years")
        for key in ("beta", "eta_years"):
            if not _number(asset.get(key), f"{field}.{key}"):
                raise ValueError(f"{field}.{key}: must be positive")


def _interval(row, period, field):
    start = _day(row.get("start"), f"{field}.start")
    end = _day(row.get("end"), f"{field}.end")
    if not period[0] <= start < end <= period[1]:
        raise ValueError(f"{field}: interval must fall within the snapshot period")
    return start, end


def _metric(value, unit, reason=None):
    metric = {"value": value, "unit": unit}
    if value is None:
        metric["reason"] = reason
    return metric


def _compare(base, variant):
    comparison = {}
    for key in sorted(base.keys() | variant.keys()):
        before = base.get(key)
        after = variant.get(key)
        unit = (before or after)["unit"]
        reason = None
        delta = None
        if before is None or after is None:
            reason = "metric_missing_in_one_run"
        elif before["unit"] != after["unit"]:
            reason = "incompatible_units"
        elif before["value"] is None or after["value"] is None:
            reason = "undefined_metric"
        else:
            delta = after["value"] - before["value"]
        comparison[key] = {
            "baseline": before, "variant": after, "delta": delta,
            "unit": unit if reason != "incompatible_units" else None,
        }
        if reason:
            comparison[key]["reason"] = reason
    return comparison


def _adapt(adapters, key, state):
    if key not in adapters:
        return None, "adapter_unavailable"
    result = adapters[key][1](deepcopy(state))
    if result is None:
        return None, "estimate_unavailable"
    return _record(deepcopy(result), key), None


def _resource_metrics(state, adapters, period, metrics):
    data = state["data"]
    tariffs = defaultdict(list)
    for tariff in _list(data.get("tariffs", []), "data.tariffs"):
        _record(tariff, "data.tariffs")
        start, end = _interval(tariff, period, "data.tariffs")
        key = tuple(_name(tariff.get(field), f"data.tariffs.{field}")
                    for field in ("office_id", "resource", "unit"))
        rate = _number(tariff.get("rate"), "data.tariffs.rate")
        tariffs[key].append((start, end, rate))
    for rates in tariffs.values():
        rates.sort()
        if any(first[1] > second[0] for first, second in zip(rates, rates[1:])):
            raise ValueError("data.tariffs: overlapping rates")

    energy, reason = _adapt(adapters, "energy", state)
    if energy is None:
        metrics["resource_cost"] = _metric(None, "RUB", reason)
        return [], {}
    estimates = _list(energy.get("usage"), "energy.usage")
    costs = []
    rows = []
    latest_end = {}
    for estimate in sorted(estimates, key=lambda row: _name(
        _record(row, "energy.usage").get("start"), "energy.usage.start"
    )):
        start, end = _interval(estimate, period, "energy.usage")
        office, resource, unit = (_name(estimate.get(field), f"energy.usage.{field}")
                                  for field in ("office_id", "resource", "unit"))
        quantity = _number(estimate.get("quantity"), "energy.usage.quantity")
        series_key = office, resource
        if start < latest_end.get(series_key, start):
            raise ValueError("energy.usage: overlapping quantities for an office and resource")
        latest_end[series_key] = end
        matching = [(first, last, rate) for first, last, rate in tariffs[office, resource, unit]
                    if first < end and last > start]
        cost = None
        if matching and matching[0][0] <= start and matching[-1][1] >= end:
            adjacent = all(a[1] == b[0] for a, b in zip(matching, matching[1:]))
            if adjacent and all(rate == matching[0][2] for _, _, rate in matching):
                cost = quantity * matching[0][2]
        costs.append(cost)
        rows.append({
            "office_id": office, "resource": resource, "start": start.isoformat(),
            "end": end.isoformat(), "quantity": _metric(quantity, unit),
            "cost": _metric(cost, "RUB", "missing_rate_or_usage_split"),
        })
    total_reason = "missing_rate_or_usage_split" if costs else "usage_unavailable"
    total = fsum(costs) if costs and None not in costs else None
    metrics["resource_cost"] = _metric(total, "RUB", total_reason)
    heat_risk = _record(energy.get("heat_risk", {}), "energy.heat_risk")
    for office_id, probability in heat_risk.items():
        _name(office_id, "energy.heat_risk.office_id")
        _number(probability, "energy.heat_risk.probability", maximum=1)
    return rows, heat_risk


def _usage_coverage(rows):
    coverage = defaultdict(list)
    for row in rows:
        key = row["office_id"], row["resource"], row["quantity"]["unit"]
        intervals = coverage[key]
        if intervals and intervals[-1][1] == row["start"]:
            intervals[-1] = (intervals[-1][0], row["end"])
        else:
            intervals.append((row["start"], row["end"]))
    return dict(coverage)


def _asset_changes(state, period):
    data = state["data"]
    inputs = state["inputs"]
    assets = {asset["id"]: asset for asset in inputs["assets"]}
    changed = {}
    capex = []
    opex = []
    for row in _list(data.get("replacements", []), "data.replacements"):
        _record(row, "data.replacements")
        key = _name(row.get("id"), "data.replacements.id")
        if key in changed or key not in assets:
            raise ValueError("data.replacements.id: unknown or repeated asset")
        day = _day(row.get("date"), "data.replacements.date")
        if not period[0] <= day < period[1]:
            raise ValueError("data.replacements.date: outside the horizon")
        replacement = deepcopy(assets[key])
        replacement["age_years"] = 0
        for field in ("beta", "eta_years", "life_years"):
            if field in row:
                replacement[field] = row[field]
        for field in ("beta", "eta_years"):
            if not _number(replacement[field], f"data.replacements.{field}"):
                raise ValueError(f"data.replacements.{field}: must be positive")
        fraction = (day - period[0]).days / (period[1] - period[0]).days
        changed[key] = fraction, replacement
        capex.append(_number(row.get("capex"), "data.replacements.capex"))
        opex.append(_number(row.get("additional_opex", 0), "data.replacements.additional_opex"))
    return changed, fsum(capex), fsum(opex)


def _analytical(state, analyze, period, versions, check):
    inputs = state["inputs"]
    changed, capex, opex = _asset_changes(state, period)
    prepared = deepcopy(inputs)
    prepared["assets"] = [
        changed[asset["id"]][1] if asset["id"] in changed and changed[asset["id"]][0] == 0
        else asset for asset in prepared["assets"]
    ]
    dated = {key: value for key, value in changed.items() if value[0] > 0}
    forecasts = {}
    for asset in prepared["assets"]:
        fraction, last = changed.get(asset["id"], (0, asset))
        forecasts[asset["id"]] = dict(
            last, age_years=last["age_years"] + prepared["horizon_years"] * (1 - fraction)
        )
    result = _analyze(analyze, prepared, versions, check)
    if dated:
        # Integrate first-failure survival before and after the scheduled replacement.
        # The side calls use one asset and no queue; expected failures are then
        # injected once into the full-horizon repair intensity below.
        probabilities = {risk["id"]: risk["probability"] for risk in result["risks"]}
        for asset in prepared["assets"]:
            if asset["id"] not in dated:
                continue
            fraction, replacement = dated[asset["id"]]
            before = _segment_risk(analyze, prepared, asset, fraction, versions, check)
            after = _segment_risk(analyze, prepared, replacement, 1 - fraction, versions, check)
            probabilities[asset["id"]] = before + (1 - before) * after
        counts = {risk["id"]: risk.get("q_effective", 1) for risk in result["risks"]}
        expected = fsum(probabilities[key] * counts[key] for key in probabilities)
        days = prepared["working_days"]
        queue_inputs = deepcopy(prepared)
        queue_inputs["assets"] = []
        if days:
            queue_inputs["other"] += expected / days
        queue_result = _analyze(analyze, queue_inputs, versions, check)
        for key in ("arrival_rate", "queue", "options", "best_crews"):
            result[key] = queue_result[key]
        result["expected_failures"] = expected
        result["failure_rate"] = expected / days if days else None
        for risk in result["risks"]:
            risk["probability"] = probabilities[risk["id"]]
    return result, forecasts, capex, opex


def _analyze(analyze, inputs, versions, check):
    check()
    result = _record(deepcopy(analyze(deepcopy(inputs))), "analyze")
    version = _name(result.get("model_version"), "analyze.model_version")
    if versions.setdefault("analytical", version) != version:
        raise ValueError("versions.analytical: analyzer version changed during the run")
    return result


def _segment_risk(analyze, inputs, asset, fraction, versions, check):
    segment = dict(inputs, assets=[asset], working_days=0, candidates=[],
                   horizon_years=inputs["horizon_years"] * fraction)
    return _analyze(analyze, segment, versions, check)["risks"][0]["probability"]


def _offices(state, forecasts, risks, analyze, versions, check):
    inputs = state["inputs"]
    data = state["data"]
    offices = {}
    for office_id, raw in _record(data.get("offices", {}), "data.offices").items():
        row = _record(raw, f"data.offices.{office_id}")
        _name(office_id, "data.offices.office_id")
        offices[office_id] = {
            "visits": _number(row.get("visits"), f"data.offices.{office_id}.visits"),
            "open_hours": _number(row.get("open_hours"), f"data.offices.{office_id}.open_hours"),
            "operators": _integer(row.get("operators"), f"data.offices.{office_id}.operators", 0),
            "service_per_hour": _number(row.get("service_per_hour"),
                                        f"data.offices.{office_id}.service_per_hour"),
            "available": row.get("available", True),
        }
        if type(offices[office_id]["available"]) is not bool:
            raise ValueError(f"data.offices.{office_id}.available: expected bool")
    if offices or "closures" in data:
        from .cascades import redistribute
        cascade = redistribute(offices, data.get("closures", {}), check=check)
    else:
        cascade = None
    projected = defaultdict(lambda: {"risks": []})
    for risk in risks:
        asset = forecasts[risk["id"]]
        row = deepcopy(risk)
        life = asset.get("life_years")
        if life is not None and not _number(life, "inputs.assets.life_years"):
            raise ValueError("inputs.assets.life_years: must be positive")
        row["novelty_pct"] = max(0, 100 * (1 - asset["age_years"] / life)) if life else None
        projected[asset["office_id"]]["risks"].append(row)
    closed_offices = set(cascade["closed"]) if cascade else set()
    for office_id, office in offices.items():
        check()
        visits = cascade["visits"][office_id] if cascade else office["visits"]
        result = projected[office_id]
        result["visits"] = _metric(visits, "visits")
        hours = office["open_hours"]
        days = inputs["working_days"]
        closed = office_id in closed_offices
        if not office["available"] or closed or not hours or not days or not office["service_per_hour"] or not office["operators"]:
            result["customer_queue"] = {"status": "unavailable", "reason": "no_open_time_or_capacity"}
            continue
        hours_per_day = hours / days
        customer = dict(inputs, planned=visits / days, other=0, assets=[],
                        mu=office["service_per_hour"] * hours_per_day, crews=office["operators"],
                        candidates=[], budget=None, max_wait_breach=None)
        queue = _analyze(analyze, customer, versions, check)["queue"]
        result["customer_queue"] = {
            "status": "stable" if queue["stable"] else "unstable",
            "hours_per_workday": hours_per_day,
            "metrics": {key: _metric(queue[key], unit.replace("jobs", "visitors"),
                                    "unstable_queue") for key, unit in QUEUE_UNITS.items()},
        }
    for row in projected.values():
        row["expected_failures"] = _metric(fsum(risk["probability"] * risk.get("q_effective", 1) for risk in row["risks"]),
                                           "failures") if row["risks"] else _metric(
                                               None, "failures", "asset_data_missing"
                                           )
    return dict(projected), cascade


def _office_metrics(office):
    metrics = {key: office[key] for key in ("visits", "expected_failures", "heat_risk")
               if key in office}
    queue = office.get("customer_queue")
    if queue and "metrics" in queue:
        for key, metric in queue["metrics"].items():
            if metric["unit"] == "workday":
                value = metric["value"]
                hours = value * queue["hours_per_workday"] if value is not None else None
                metric = _metric(hours, "hour", metric.get("reason"))
            metrics[f"customer_{key}"] = metric
    return metrics


def _outages(data, period, projected):
    totals = []
    by_service = {}
    for row in _list(data.get("outages", []), "data.outages"):
        _record(row, "data.outages")
        office = _name(row.get("office_id"), "data.outages.office_id")
        service = _name(row.get("service"), "data.outages.service")
        if (office, service) in by_service:
            raise ValueError("data.outages.service: aggregate repeated outages first")
        by_service[office, service] = True
        duration = _number(row.get("duration_hours"), "data.outages.duration_hours",
                           maximum=(period[1] - period[0]).days * 24)
        reserve = _number(row.get("reserve_hours"), "data.outages.reserve_hours")
        loss_rate = row.get("loss_per_hour")
        if loss_rate is not None:
            _number(loss_rate, "data.outages.loss_per_hour")
        downtime = max(0, duration - reserve)
        loss = downtime * loss_rate if loss_rate is not None else (None if downtime else 0)
        totals.append(loss)
        projected.setdefault(office, {"risks": []}).setdefault("services", {})[service] = {
            "unavailable": _metric(downtime, "hour"),
            "available_during_outage": _metric(
                1 - downtime / duration if duration else 1, "ratio"
            ),
            "loss": _metric(loss, "RUB", "missing_loss_rate"),
        }
    return fsum(totals) if None not in totals else None


def _budget(data, metrics):
    if "budget" not in data:
        return
    budget = _record(data["budget"], "data.budget")
    limit = _number(budget.get("limit"), "data.budget.limit")
    committed = _number(budget.get("committed"), "data.budget.committed")
    if "deferred_jobs" in budget:
        if "deferred_cost" in budget:
            raise ValueError("data.budget: provide deferred_jobs or deferred_cost")
        rows = _list(budget["deferred_jobs"], "data.budget.deferred_jobs")
        costs = {}
        for row in rows:
            _record(row, "data.budget.deferred_jobs")
            job_id = _name(row.get("id"), "data.budget.deferred_jobs.id")
            if job_id in costs:
                raise ValueError("data.budget.deferred_jobs.id: duplicate job")
            costs[job_id] = _number(row.get("cost"), "data.budget.deferred_jobs.cost")
        debt = fsum(costs.values())
    else:
        debt = _number(budget.get("deferred_cost"), "data.budget.deferred_cost")
    metrics["budget_gap"] = _metric(max(0, committed - limit), "RUB")
    metrics["infrastructure_debt"] = _metric(debt, "RUB")


def _events(state, adapters, period, metrics, check, max_nodes, max_events):
    data = state["data"]
    if "events" not in data:
        return None
    from .events import simulate

    travel = None
    if "travel" in adapters:
        context = deepcopy(data.get("route"))

        def travel(crew, job, hour):
            return adapters["travel"][1](context, crew, job, hour)

    result = simulate(data["events"], travel=travel, check=check,
                      max_hours=(period[1] - period[0]).days * 24,
                      max_nodes=max_nodes, max_events=max_events)
    for key, unit in (("mean_wait_hours", "hour"), ("mean_restoration_hours", "hour"),
                      ("mean_queue_jobs", "jobs"), ("loss_rub", "RUB")):
        metrics[f"events_{key}"] = _metric(result[key], unit, "no_observed_hours_or_jobs")
    return result


def _evaluate(state, analyze, adapters, period, versions, check, max_nodes, max_events):
    check()
    analytical, assets, capex, opex = _analytical(state, analyze, period, versions, check)
    inputs = state["inputs"]
    data = state["data"]
    projected, cascade = _offices(state, assets, analytical["risks"], analyze, versions, check)
    metrics = {
        "expected_failures": _metric(analytical["expected_failures"], "failures"),
        "failure_rate": _metric(analytical["failure_rate"], "jobs/workday", "no_working_days"),
        "arrival_rate": _metric(analytical["arrival_rate"], "jobs/workday", "no_working_days"),
        "crews": _metric(inputs["crews"], "crews"),
        "staffing_cost": _metric(inputs["crews"] * inputs["crew_cost"], "RUB/workday"),
        "capex": _metric(capex, "RUB"),
        "additional_opex": _metric(opex, "RUB"),
    }
    queue = analytical["queue"]
    reason = "unstable_queue" if queue is not None else "no_working_days"
    for key, unit in QUEUE_UNITS.items():
        metrics[f"repair_{key}"] = _metric(queue[key] if queue is not None else None, unit, reason)
    delay_cost = queue["lq"] * inputs["waiting_loss"] if queue and queue["stable"] else None
    metrics["repair_delay_cost"] = _metric(delay_cost, "RUB/workday", reason)
    metrics["repair_total_cost"] = _metric(
        delay_cost + metrics["staffing_cost"]["value"] if delay_cost is not None else None,
        "RUB/workday", reason,
    )
    _budget(data, metrics)
    metrics["outage_loss"] = _metric(_outages(data, period, projected), "RUB", "missing_loss_rate")
    if cascade:
        metrics["lost_or_deferred_visits"] = _metric(cascade["lost_or_deferred"], "visits")

    energy_state = deepcopy(state)
    if cascade:
        for office_id, visits in cascade["visits"].items():
            energy_state["data"]["offices"][office_id]["visits"] = visits
    check()
    usage, heat_risk = _resource_metrics(energy_state, adapters, period, metrics)
    for office_id in projected.keys() | heat_risk.keys():
        office = projected.setdefault(office_id, {"risks": []})
        office["heat_risk"] = _metric(heat_risk.get(office_id), "probability", "estimate_unavailable")
    for row in usage:
        projected.setdefault(row["office_id"], {"risks": []}).setdefault("resources", []).append(row)
    route_result = None
    route_reason = "route_input_missing"
    if "route" in data:
        check()
        route_result, route_reason = _adapt(adapters, "route", state)
    for key, unit in (("travel_hours", "hour"), ("restoration_hours", "hour"), ("loss", "RUB")):
        value = route_result.get(key) if route_result is not None else None
        if value is not None:
            _number(value, f"route.{key}")
        metrics[f"route_{key}"] = _metric(value, unit, route_reason or "estimate_unavailable")

    result = {
        "analytical": analytical, "metrics": metrics, "offices": projected,
        "cascade": cascade, "route": route_result,
        "events": _events(state, adapters, period, metrics, check, max_nodes, max_events),
        "series": {"staffing": deepcopy(analytical["options"]), "resources": usage},
    }
    return result


def _validate_state(state, max_years, max_nodes):
    _validate_inputs(state.get("inputs"), max_years, max_nodes)
    data = _record(state["data"], "data")
    _known(data, DATA_FIELDS, "data")
    offices = _record(data.get("offices", {}), "data.offices")
    office_ids = set(offices) | {asset["office_id"] for asset in state["inputs"]["assets"]}
    for key in ("weather", "resources", "route"):
        if key in data:
            _record(data[key], f"data.{key}")
    for key in ("tariffs", "outages"):
        for row in _list(data.get(key, []), f"data.{key}"):
            office_ids.add(_name(_record(row, f"data.{key}").get("office_id"), f"data.{key}.office_id"))
    if len(office_ids) > max_nodes:
        raise ValueError("data.offices: node limit exceeded")


def run(snapshot, overrides, analyze, *, adapters=None, expected_versions=None,
        max_years=10, max_nodes=40_000, max_events=200_000, cancelled=None):
    """Compare an unchanged snapshot with one scenario. See SCENARIOS.md."""
    started = monotonic()

    def check():
        if cancelled is not None and cancelled():
            raise Cancelled("scenario cancelled")

    if cancelled is not None and not callable(cancelled):
        raise ValueError("cancelled: expected callable")
    check()
    _record(snapshot, "snapshot")
    snap_id = _name(snapshot.get("id"), "snapshot.id")
    snap_version = _name(snapshot.get("version"), "snapshot.version")
    period = _record(snapshot.get("period"), "snapshot.period")
    dates = (_day(period.get("start"), "snapshot.period.start"),
             _day(period.get("end"), "snapshot.period.end"))
    if dates[1] < dates[0]:
        raise ValueError("snapshot.period.end: precedes start")
    _name(period.get("timezone"), "snapshot.period.timezone")
    _record(snapshot.get("calendar"), "snapshot.calendar")
    _record(snapshot.get("units"), "snapshot.units")
    _list(snapshot.get("sources"), "snapshot.sources")
    _number(max_years, "max_years")
    _integer(max_nodes, "max_nodes")
    if not callable(analyze):
        raise ValueError("analyze: expected callable")
    _integer(max_events, "max_events")

    adapters = _record({} if adapters is None else adapters, "adapters")
    _known(adapters, {"energy", "route", "travel"}, "adapters")
    versions = {"runner": MODEL_VERSION}
    for key, adapter in adapters.items():
        if not isinstance(adapter, (list, tuple)) or len(adapter) != 2 or not callable(adapter[1]):
            raise ValueError(f"adapters.{key}: expected (version, callable)")
        versions[key] = _name(adapter[0], f"adapters.{key}.version")
    required = _record({} if expected_versions is None else expected_versions, "expected_versions")
    if "analytical" in required:
        versions["analytical"] = _name(required["analytical"], "expected_versions.analytical")

    baseline = deepcopy(snapshot)
    baseline.setdefault("data", {})
    _validate_state(baseline, max_years, max_nodes)
    if (dates[0] == dates[1]) != (baseline["inputs"]["horizon_years"] == 0):
        raise ValueError("inputs.horizon_years: zero duration must agree with the snapshot period")
    _known(_record(overrides, "overrides"), {"inputs", "data"}, "overrides")
    variant = deepcopy(baseline)
    for key, changes in overrides.items():
        changes = _record(changes, f"overrides.{key}")
        if key == "inputs" and changes.keys() & {"working_days", "horizon_years"}:
            raise ValueError("overrides.inputs: horizon and working calendar belong to the snapshot")
        variant[key].update(deepcopy(changes))
    _validate_state(variant, max_years, max_nodes)

    data_blocks = (baseline["data"], variant["data"])
    if any(data.get("offices") or "closures" in data for data in data_blocks):
        from .cascades import MODEL_VERSION as CASCADE_VERSION
        versions["cascades"] = CASCADE_VERSION
    if any("events" in data for data in data_blocks):
        from .events import MODEL_VERSION as EVENT_VERSION
        versions["events"] = EVENT_VERSION
    for key, version in required.items():
        if key not in versions or versions[key] != version:
            raise ValueError(f"versions.{key}: requested version is unavailable")
    if expected_versions is not None and (extra := versions.keys() - required.keys()):
        raise ValueError(f"versions.{sorted(extra)[0]}: model was not present in the saved run")

    base_result = _evaluate(baseline, analyze, adapters, dates, versions, check, max_nodes, max_events)
    variant_result = _evaluate(variant, analyze, adapters, dates, versions, check, max_nodes, max_events)
    base_metrics = base_result["metrics"]
    variant_metrics = variant_result["metrics"]
    comparison = _compare(base_metrics, variant_metrics)
    base_offices, variant_offices = base_result["offices"], variant_result["offices"]
    office_comparison = {
        office: _compare(_office_metrics(base_offices.get(office, {})),
                         _office_metrics(variant_offices.get(office, {})))
        for office in sorted(base_offices.keys() | variant_offices.keys())
    }
    resource = comparison["resource_cost"]
    if (resource["delta"] is not None and
            _usage_coverage(base_result["series"]["resources"]) != _usage_coverage(variant_result["series"]["resources"])):
        resource.update(delta=None, reason="different_usage_coverage")
    net_saving = None
    payback = None
    payback_reason = "no_modeled_replacement"
    base_replacements = baseline["data"].get("replacements", [])
    variant_replacements = variant["data"].get("replacements", [])
    if resource["delta"] is not None:
        net_saving = (base_metrics["resource_cost"]["value"] - variant_metrics["resource_cost"]["value"]
                      - variant_metrics["additional_opex"]["value"] + base_metrics["additional_opex"]["value"])
        years = baseline["inputs"]["horizon_years"]
        capex = variant_metrics["capex"]["value"] - base_metrics["capex"]["value"]
        if base_replacements != variant_replacements:
            payback_reason = "no_positive_saving_or_horizon"
            if net_saving > 0 and years > 0 and capex >= 0:
                payback = capex * years * 12 / net_saving
    elif base_replacements != variant_replacements:
        payback_reason = resource["reason"]
    check()
    return {
        "snapshot_id": snap_id, "snapshot_version": snap_version,
        "period": deepcopy(period), "calendar": deepcopy(snapshot["calendar"]),
        "horizon": {key: baseline["inputs"][key] for key in ("horizon_years", "working_days")},
        "sources": deepcopy(snapshot["sources"]), "units": deepcopy(snapshot["units"]),
        "versions": versions, "elapsed_seconds": monotonic() - started,
        "overrides": deepcopy(overrides),
        "baseline": {"state": baseline, **base_result},
        "variant": {"state": variant, **variant_result},
        "comparison": comparison, "office_comparison": office_comparison,
        "limits": {"max_years": max_years, "max_nodes": max_nodes, "max_events": max_events},
        "economics": {
            "resource_saving_net_opex": _metric(net_saving, "RUB", resource.get("reason")),
            "simple_payback": _metric(payback, "month", payback_reason),
        },
        "assumptions": ["Both runs use the same snapshot and period."],
        "limitations": [
            "Analytical repair wait and route restoration are separate estimates.",
            "Simple payback extrapolates the modeled period at a constant annual rate.",
        ],
    }
