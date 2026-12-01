"""Reference case from NAV-05 for the local crisis navigator."""

from itertools import permutations
from math import dist


def reference_case(payload):
    speed = payload.get("speed_kmh", 30)
    loss_d = payload.get("loss_d", 5000)
    shift_end = payload.get("shift_hours")
    if type(speed) not in (int, float) or not 1 <= speed <= 150:
        raise ValueError("Укажите скорость от 1 до 150 км/ч.")
    if type(loss_d) not in (int, float) or not 0 <= loss_d <= 1_000_000:
        raise ValueError("Укажите потери в точке D от 0 до 1 000 000 ₽/ч.")
    if shift_end is not None and (type(shift_end) not in (int, float) or not 0 <= shift_end <= 24):
        raise ValueError("Укажите длительность смены от 0 до 24 часов.")

    points = {"base": (25, 120), "A": (65, 75), "B": (135, 160), "C": (200, 55), "D": (300, 130)}
    legs = []
    for origin, destination in permutations(points, 2):
        distance = dist(points[origin], points[destination]) / 25
        legs.append({"from_node": origin, "to_node": destination,
                     "hours": distance / speed, "distance_km": distance})
    jobs = [
        {"id": node, "node": node, "label": f"Инцидент {node}", "repair_hours": repair, "loss_per_hour": loss}
        for node, repair, loss in (("A", 0.5, 300), ("B", 1, 2000), ("C", 0.75, 800), ("D", 1.5, loss_d))
    ]
    return {
        "crew": {"id": "Демо-бригада", "start_node": "base", "skills": [], "shift_end_hours": shift_end},
        "jobs": jobs, "legs": legs, "travel_cost_per_km": 25,
        "source": {"id": "NAV-05-reference/1", "label": "Контрольный набор A–D из ТЗ", "notes": [
            f"Поездки по прямой на условной плоскости, скорость {speed:g} км/ч, стоимость 25 ₽/км.",
            "Потери начисляются с начала планирования до завершения работы. Штрафы SLA не заданы.",
        ]},
    }
