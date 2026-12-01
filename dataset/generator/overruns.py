"""Deterministic physical faults and independent evaluation windows."""

from datetime import date, timedelta

from dataset.generator.population import START_DATE

DAY = timedelta(days=1)
RELEASE_ID = "pei-demo-2026q3-v2-overruns"


def office_faults(number, heating):
    resources = ["electricity", "water"]
    if heating in {"district", "gas"}:
        resources.append("heat" if heating == "district" else "gas")
    faults = []
    for year in range(2023, 2027):
        resource = resources[(number // 2 + year) % len(resources)]
        variant = (number + year) % 4
        if variant == 3 and resource in {"heat", "gas"}:
            variant = 2
        if resource in {"heat", "gas"}:
            month = 11 if year == 2023 else 2
        else:
            month = 11 if year == 2023 else 5
        start = date(year, month, 1) + (number % 12) * DAY
        duration = (2, 4, 25, 60)[variant]
        causes = {
            "electricity": ("ventilation_fault", "night_load", "equipment_degradation", "equipment_degradation"),
            "water": ("pipe_leak", "intermittent_leak", "pipe_leak", "persistent_leak"),
            "heat": ("heating_fault", "heating_fault", "heating_control_drift", "heating_control_drift"),
            "gas": ("boiler_fault", "boiler_fault", "boiler_efficiency_drift", "boiler_efficiency_drift"),
        }
        starts = (start, start + 10 * DAY) if variant == 1 else (start,)
        if variant == 3 and year == 2023:
            starts = (date.fromisoformat(START_DATE),)
        for left in starts:
            faults.append({
                "office_id": f"V2-OPS-{number:04d}", "resource": resource,
                "start": left.isoformat(), "end_exclusive": (left + duration * DAY).isoformat(),
                "cause": causes[resource][variant],
                "kind": ("strong", "strong", "drift", "chronic")[variant],
            })
    return faults


def extra_use(fault, day, area, heat_load):
    elapsed = (day - date.fromisoformat(fault["start"])).days
    strength = {"strong": 1.0, "drift": 0.12 + min(elapsed, 24) * .004, "chronic": .45}[fault["kind"]]
    return strength * {
        "electricity": 24 + area * .70,
        "water": 1.5 + area * .10,
        "gas": heat_load / 8.6,
        "heat": heat_load * .000859845,
    }[fault["resource"]]
