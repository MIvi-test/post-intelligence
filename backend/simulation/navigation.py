"""Exact one-crew comparison on a frozen directed travel matrix (NAV-02–05)."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from itertools import permutations
from math import fsum
from time import monotonic

from .runner import _list, _name, _number, _record


MODEL_VERSION = "crisis-routing/1"
MAX_JOBS = 8
MAX_HOURS = 24 * 366
MAX_COST = 10**12
TIME_LIMIT_SECONDS = 3


def _optional_hours(row, field):
    value = row.get(field)
    return None if value is None else _number(value, field, maximum=MAX_HOURS)


def _flag(row, field, default):
    value = row.get(field, default)
    if type(value) is not bool:
        raise ValueError(f"{field}: expected bool")
    return value


@dataclass(frozen=True, slots=True)
class Job:
    id: str
    node: str
    label: str
    repair_hours: float
    loss_per_hour: float
    skill: str | None
    available: bool
    safety_priority: bool
    service_from_hours: float | None
    arrival_deadline_hours: float | None
    completion_deadline_hours: float | None
    completion_target_hours: float | None
    late_penalty_per_hour: float

    @classmethod
    def from_record(cls, value):
        row = _record(value, "job")
        skill = row.get("required_skill")
        target = _optional_hours(row, "completion_target_hours")
        penalty = _number(row.get("late_penalty_per_hour", 0), "late_penalty_per_hour", maximum=MAX_COST)
        if penalty and target is None:
            raise ValueError("completion_target_hours: required for a lateness penalty")
        return cls(
            id=_name(row.get("id"), "job.id"), node=_name(row.get("node"), "job.node"),
            label=_name(row.get("label"), "job.label"),
            repair_hours=_number(row.get("repair_hours"), "repair_hours", maximum=MAX_HOURS),
            loss_per_hour=_number(row.get("loss_per_hour"), "loss_per_hour", maximum=MAX_COST),
            skill=None if skill is None else _name(skill, "required_skill"),
            available=_flag(row, "available", True),
            safety_priority=_flag(row, "safety_priority", False),
            service_from_hours=_optional_hours(row, "service_from_hours"),
            arrival_deadline_hours=_optional_hours(row, "arrival_deadline_hours"),
            completion_deadline_hours=_optional_hours(row, "completion_deadline_hours"),
            completion_target_hours=target, late_penalty_per_hour=penalty,
        )


def _legs(records, nodes):
    pairs = {}
    for value in _list(records, "legs"):
        leg = _record(value, "leg")
        origin = _name(leg.get("from_node"), "leg.from_node")
        destination = _name(leg.get("to_node"), "leg.to_node")
        pair = (origin, destination)
        if origin not in nodes or destination not in nodes or pair in pairs:
            raise ValueError("legs: unknown node or duplicate direction")
        hours = _number(leg.get("hours"), "leg.hours", maximum=MAX_HOURS)
        distance = _number(leg.get("distance_km"), "leg.distance_km", maximum=100_000)
        if origin == destination and (hours or distance):
            raise ValueError("legs: both values must be zero for the same node")
        pairs[pair] = (hours, distance)
    for node in nodes:
        pairs[node, node] = (0, 0)
    return pairs


def _evaluate(order, start_node, legs, shift_end, travel_rate):
    previous = start_node
    completed = 0
    done_regular = False
    steps = []
    for job in order:
        if done_regular and job.safety_priority:
            return None, (job.id, "Работа с аварийным приоритетом должна выполняться раньше обычных работ.")
        done_regular = done_regular or not job.safety_priority
        leg = legs.get((previous, job.node))
        if leg is None:
            return None, (job.id, f"Матрица не содержит поездку {previous} → {job.node}.")
        hours, distance = leg
        arrival = completed + hours
        service_start = max(arrival, job.service_from_hours or 0)
        completed = service_start + job.repair_hours
        if job.arrival_deadline_hours is not None and arrival > job.arrival_deadline_hours:
            return None, (job.id, "Обязательный срок прибытия превышен.")
        if job.completion_deadline_hours is not None and completed > job.completion_deadline_hours:
            return None, (job.id, "Обязательный срок завершения превышен.")
        if shift_end is not None and completed > shift_end:
            return None, (job.id, "Работа выходит за окончание смены.")
        target = job.completion_target_hours
        late_hours = max(0, completed - target) if target is not None else 0
        steps.append({
            "id": job.id, "label": job.label, "node": job.node,
            "arrival_hours": arrival, "service_start_hours": service_start, "completion_hours": completed,
            "travel_hours": hours, "distance_km": distance, "loss_rub": job.loss_per_hour * completed,
            "arrival_deadline_hours": job.arrival_deadline_hours,
            "completion_deadline_hours": job.completion_deadline_hours,
            "completion_target_hours": target, "penalty_rub": late_hours * job.late_penalty_per_hour,
        })
        previous = job.node
    distance = fsum(step["distance_km"] for step in steps)
    lost = fsum(step["loss_rub"] for step in steps)
    penalty = fsum(step["penalty_rub"] for step in steps)
    travel_cost = travel_rate * distance
    return {
        "steps": steps, "distance_km": distance,
        "travel_hours": fsum(step["travel_hours"] for step in steps),
        "restoration_hours": completed, "loss_rub": lost, "travel_cost_rub": travel_cost,
        "penalty_rub": penalty, "total_cost_rub": fsum((lost, travel_cost, penalty)),
    }, None


def compare_routes(case):
    """Compare shortest and least-cost complete plans; times start at hour zero."""
    case = _record(case, "case")
    records = _list(case.get("jobs"), "jobs")
    if not 1 <= len(records) <= MAX_JOBS:
        raise ValueError(f"Укажите от 1 до {MAX_JOBS} заявок.")
    jobs = sorted((Job.from_record(row) for row in records), key=lambda job: job.id)
    if len({job.id for job in jobs}) != len(jobs):
        raise ValueError("jobs: duplicate id")
    crew = _record(case.get("crew"), "crew")
    crew_id = _name(crew.get("id"), "crew.id")
    start_node = _name(crew.get("start_node"), "crew.start_node")
    skills = {_name(skill, "crew.skills") for skill in _list(crew.get("skills"), "crew.skills")}
    shift_end = _optional_hours(crew, "shift_end_hours")
    travel_rate = _number(case.get("travel_cost_per_km"), "travel_cost_per_km", maximum=MAX_COST)
    legs = _legs(case.get("legs"), {start_node, *(job.node for job in jobs)})
    source = _record(case.get("source"), "source")

    shortest = economic = None
    evaluated = feasible = 0
    reasons = defaultdict(set)
    for job in jobs:
        if not job.available:
            reasons[job.id].add("Объект недоступен.")
        if job.skill is not None and job.skill not in skills:
            reasons[job.id].add(f"Бригаде требуется компетенция «{job.skill}».")

    if not reasons:
        deadline = monotonic() + TIME_LIMIT_SECONDS
        for order in permutations(jobs):
            if monotonic() >= deadline:
                raise TimeoutError("Расчёт маршрута превысил лимит времени.")
            evaluated += 1
            plan, violation = _evaluate(order, start_node, legs, shift_end, travel_rate)
            if violation is not None:
                job_id, reason = violation
                reasons[job_id].add(reason)
                continue
            feasible += 1
            # Перестановки перебираются в порядке идентификаторов. При равенстве сохраняем первую.
            if shortest is None or plan["distance_km"] < shortest["distance_km"]:
                shortest = plan
            if economic is None or plan["total_cost_rub"] < economic["total_cost_rub"]:
                economic = plan

    return {
        "status": "succeeded" if feasible else "infeasible",
        "model_version": MODEL_VERSION, "source": deepcopy(source), "crew_id": crew_id,
        "evaluated_orders": evaluated, "feasible_orders": feasible,
        "plans": {"shortest": shortest, "economic": economic},
        "savings_rub": shortest["total_cost_rub"] - economic["total_cost_rub"] if feasible else None,
        "unassigned": [] if feasible else [
            {"id": job.id, "label": job.label,
             "reasons": sorted(reasons[job.id]) or ["Общий допустимый маршрут для всех заявок отсутствует."]}
            for job in jobs
        ],
        "inputs": deepcopy(case),
    }
