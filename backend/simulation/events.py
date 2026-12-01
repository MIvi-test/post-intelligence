"""Finite-horizon repair dispatch, using elapsed hours and stable event order."""

from collections import defaultdict
from heapq import heappop, heappush
from itertools import count
from math import fsum

import simpy

from .runner import _integer, _list, _name, _number, _record


MODEL_VERSION = "events/1"


def _stock(value, field):
    return {_name(key, field): _integer(quantity, f"{field}.{key}", 0)
            for key, quantity in _record(value, field).items()}


def _crews(rows):
    crews = {}
    for row in _list(rows, "events.crews"):
        row = _record(row, "events.crews")
        crew_id = _name(row.get("id"), "events.crews.id")
        if crew_id in crews:
            raise ValueError("events.crews.id: duplicate crew")
        shifts = []
        for interval in _list(row.get("shifts"), "events.crews.shifts"):
            if not isinstance(interval, list) or len(interval) != 2:
                raise ValueError("events.crews.shifts: expected [start, end]")
            start, end = (_number(value, "events.crews.shifts") for value in interval)
            if start >= end:
                raise ValueError("events.crews.shifts: expected start < end")
            shifts.append((start, end))
        shifts.sort()
        if any(first[1] > second[0] for first, second in zip(shifts, shifts[1:])):
            raise ValueError("events.crews.shifts: overlapping shifts")
        crews[crew_id] = {
            "id": crew_id, "office_id": _name(row.get("office_id"), "events.crews.office_id"),
            "skills": [_name(skill, "events.crews.skills")
                       for skill in _list(row.get("skills", []), "events.crews.skills")],
            "shifts": shifts, "busy": False,
        }
    return crews


def _job(row, backlog):
    row = _record(row, "events.jobs")
    arrived = _number(row.get("arrival", 0 if backlog else None), "events.jobs.arrival",
                      minimum=float("-inf") if backlog else 0, maximum=0 if backlog else None)
    skill = row.get("skill")
    return {
        "id": _name(row.get("id"), "events.jobs.id"),
        "office_id": _name(row.get("office_id"), "events.jobs.office_id"),
        "arrival": arrived,
        "priority": _integer(row.get("priority", 0), "events.jobs.priority", 0),
        "skill": _name(skill, "events.jobs.skill") if skill is not None else None,
        "duration": _number(row.get("repair_hours"), "events.jobs.repair_hours"),
        "travel": _number(row.get("travel_hours", 0), "events.jobs.travel_hours"),
        "loss_rate": _number(row.get("loss_per_hour", 0), "events.jobs.loss_per_hour"),
        "parts": _stock(row.get("parts", {}), "events.jobs.parts"),
    }


def _assign(waiting, crews, stock, clock, travel, schedule, check):
    idle = [(crew, end) for crew in crews.values() if not crew["busy"]
            for start, end in crew["shifts"] if start <= clock < end]
    if not idle:
        return
    remaining = []
    while waiting and idle:
        check()
        priority, arrival, order, job = heappop(waiting)
        if any(stock.get(part, 0) < quantity for part, quantity in job["parts"].items()):
            remaining.append((priority, arrival, order, job))
            continue
        eligible = []
        for index, (crew, end) in enumerate(idle):
            if job["skill"] is not None and job["skill"] not in crew["skills"]:
                continue
            trip = job["travel"]
            if travel is not None:
                trip = travel({key: crew[key] for key in ("id", "office_id")},
                              {key: job[key] for key in ("id", "office_id")}, clock)
                if trip is None:
                    continue
                trip = _number(trip, "events.travel")
            finish = clock + trip + job["duration"]
            if finish <= end:
                eligible.append((finish, crew["id"], index, trip))
        if not eligible:
            remaining.append((priority, arrival, order, job))
            continue
        finish, crew_id, index, trip = min(eligible)
        crew, _ = idle.pop(index)
        for part, quantity in job["parts"].items():
            if quantity:
                stock[part] -= quantity
        crew["busy"] = True
        job.update(crew_id=crew_id, dispatched=clock, onsite=clock + trip)
        schedule(finish, "done", job)
    for item in remaining:
        heappush(waiting, item)


def _statistics(jobs, observation_start, horizon, crisis, sla, queue_area, loss):
    observed = [job for job in jobs.values()
                if crisis or job["arrival"] >= observation_start]
    completed = [job for job in observed if "completed" in job]
    dispatched = [job for job in observed if "dispatched" in job]
    waits = [job["dispatched"] - job["arrival"] for job in dispatched]
    restorations = [job["completed"] - job["arrival"] for job in completed]
    known_breaches = sum((job.get("completed", horizon) - job["arrival"]) > sla
                         for job in observed)
    unknown = sum("completed" not in job and horizon - job["arrival"] <= sla for job in observed)
    observed_hours = horizon - observation_start
    unfinished = [
        {
            "id": job["id"], "office_id": job["office_id"], "arrival": job["arrival"],
            "crew_id": job.get("crew_id"), "onsite": job.get("onsite"),
            "status": ("waiting" if "dispatched" not in job
                       else "traveling" if job["onsite"] > horizon else "repairing"),
        }
        for job in jobs.values() if "completed" not in job
    ]
    count_observed = len(observed)
    return {
        "model_version": MODEL_VERSION, "mode": "crisis" if crisis else "stationary",
        "horizon_hours": horizon, "warmup_hours": observation_start,
        "observed_jobs": count_observed, "completed_jobs": len(completed),
        "queue_area_job_hours": queue_area,
        "mean_queue_jobs": queue_area / observed_hours if observed_hours else None,
        "loss_rub": loss, "unfinished": unfinished,
        "mean_wait_hours": fsum(waits) / len(waits) if waits else None,
        "mean_restoration_hours": fsum(restorations) / len(restorations) if restorations else None,
        "sla": {
            "restoration_limit_hours": sla, "known_breaches": known_breaches,
            "unresolved_before_limit": unknown,
            "breach_fraction_lower": known_breaches / count_observed if count_observed else None,
            "breach_fraction_upper": (known_breaches + unknown) / count_observed if count_observed else None,
        },
        "limitations": [
            "Wait and restoration means use dispatched and completed cohort subsets respectively.",
            "SLA bounds include right-censored jobs; duration includes travel and repair once.",
        ],
    }


def simulate(config, *, travel=None, check=lambda: None, max_events=200_000,
             max_hours=87_840, max_nodes=40_000):
    """Simulate existing and future jobs with shift-contained, non-preemptive work."""
    _record(config, "events")
    max_events = _integer(max_events, "max_events")
    max_nodes = _integer(max_nodes, "max_nodes")
    max_hours = _number(max_hours, "max_hours")
    horizon = _number(config.get("horizon_hours"), "events.horizon_hours", maximum=max_hours)
    mode = config.get("mode", "crisis")
    if mode not in ("crisis", "stationary"):
        raise ValueError("events.mode: expected crisis or stationary")
    crisis = mode == "crisis"
    warmup = _number(config.get("warmup_hours", 0), "events.warmup_hours", maximum=horizon)
    backlog = _list(config.get("backlog", []), "events.backlog")
    arrivals = _list(config.get("arrivals", []), "events.arrivals")
    deliveries = _list(config.get("deliveries", []), "events.deliveries")
    crew_rows = _list(config.get("crews"), "events.crews")
    if (crisis and warmup) or (not crisis and (backlog or warmup >= horizon)):
        raise ValueError("events.warmup_hours: incompatible with mode, backlog or horizon")
    sla = _number(config.get("sla_hours"), "events.sla_hours")
    stock = _stock(config.get("parts", {}), "events.parts")
    crews = _crews(crew_rows)
    office_ids = {crew["office_id"] for crew in crews.values()}
    if len(crews) > max_nodes:
        raise ValueError("events.crews: node limit exceeded")
    if travel is not None and not callable(travel):
        raise ValueError("events.travel: expected callable")

    environment = simpy.Environment()
    ready = []
    waiting = []
    seq = count()
    registered = set()
    jobs = {}

    def schedule(at, kind, payload):
        index = next(seq)
        if index >= max_events:
            raise ValueError("events: event limit exceeded")
        event = environment.timeout(at - environment.now)
        event.callbacks.append(lambda _: ready.append((index, kind, payload)))

    for crew in crews.values():
        for start, _ in crew["shifts"]:
            if start <= horizon:
                schedule(start, "shift", None)
    for initial, rows in ((True, backlog), (False, arrivals)):
        for row in rows:
            check()
            job = _job(row, initial)
            if job["id"] in registered:
                raise ValueError("events.jobs.id: duplicate job")
            registered.add(job["id"])
            office_ids.add(job["office_id"])
            if len(office_ids) > max_nodes:
                raise ValueError("events.jobs.office_id: node limit exceeded")
            if job["arrival"] <= horizon:
                schedule(max(0, job["arrival"]), "arrival", job)
    for row in deliveries:
        _record(row, "events.deliveries")
        at = _number(row.get("at"), "events.deliveries.at")
        supplied = _stock(row.get("parts"), "events.deliveries.parts")
        if at <= horizon:
            schedule(at, "delivery", supplied)

    clock = 0
    queue_area = 0
    loss = 0
    rate = 0
    while environment.peek() <= horizon:
        check()
        next_time = environment.peek()
        observed = max(0, next_time - max(clock, warmup))
        queue_area += len(waiting) * observed
        loss += rate * observed
        clock = next_time
        change = []
        while environment.peek() == clock:
            environment.step()
            index, kind, payload = ready.pop()
            if kind == "arrival":
                jobs[payload["id"]] = payload
                heappush(waiting, (-payload["priority"], payload["arrival"], index, payload))
                change.append(payload["loss_rate"])
            elif kind == "done":
                crew = crews[payload["crew_id"]]
                crew.update(busy=False, office_id=payload["office_id"])
                payload["completed"] = clock
                change.append(-payload["loss_rate"])
            elif kind == "delivery":
                for part, quantity in payload.items():
                    stock[part] = stock.get(part, 0) + quantity
        rate = max(0, fsum([rate, *change]))
        if clock < horizon:
            _assign(waiting, crews, stock, clock, travel, schedule, check)
    observed = horizon - max(clock, warmup)
    queue_area += len(waiting) * observed
    loss += rate * observed
    check()
    result = _statistics(jobs, warmup, horizon, crisis, sla, queue_area, loss)
    result["jobs"] = list(jobs.values())
    result["remaining_parts"] = stock
    return result
