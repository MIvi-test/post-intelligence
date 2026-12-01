"""Offline scenario S06: cold weather changes demand without injecting an outage."""

from datetime import date, timedelta

RELEASE_ID = "pei-demo-2026q3-v2-cold-wave"
WINDOWS = (
    ("arkhangelsk", "2024-01-15", 4, -7),
    ("murmansk", "2024-02-05", 7, -11),
    ("vologda", "2025-01-20", 5, -8),
    ("novosibirsk", "2026-02-09", 6, -10),
)


def plan():
    return [
        {"id": f"S06-{index:02d}", "mechanism": "cold_wave_without_equipment_failure",
         "climate_point_id": f"{region}-climate-2", "control_climate_point_id": f"{region}-climate-1",
         "start": start, "end_exclusive": (date.fromisoformat(start) + timedelta(days=length)).isoformat(),
         "delta_c": delta, "expected": "Heating demand rises at matched dates; no outage is injected."}
        for index, (region, start, length, delta) in enumerate(WINDOWS, 1)
    ]


def apply(temperatures, episodes):
    for episode in episodes:
        series = temperatures[episode["climate_point_id"]]
        day = date.fromisoformat(episode["start"])
        end = date.fromisoformat(episode["end_exclusive"])
        while day < end:
            series[day] = round(series[day] + episode["delta_c"], 2)
            day += timedelta(days=1)
