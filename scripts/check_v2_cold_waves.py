"""Compare the S06 variant to the unchanged v2 release with offline labels."""

import argparse
import csv
import io
import json
from datetime import date, timedelta
from decimal import Decimal
from zipfile import ZipFile


def rows(archive, table):
    with io.TextIOWrapper(archive.open(f"{table}.csv"), encoding="utf-8") as stream:
        yield from csv.DictReader(stream)


def check(base, variant, truth):
    episodes = truth["episodes"]
    if len(episodes) != 4 or len({item["climate_point_id"] for item in episodes}) != 4:
        raise ValueError("Expected four distinct S06 climate points")
    windows = {}
    deltas = {}
    for item in episodes:
        start, end = (date.fromisoformat(item[key]) for key in ("start", "end_exclusive"))
        duration, drop = (end - start).days, item["delta_c"]
        if not 3 <= duration <= 7 or not -12 <= drop <= -5:
            raise ValueError(f'{item["id"]}: invalid cold-wave parameters')
        days = {(start + timedelta(days=index)).isoformat() for index in range(duration)}
        point = item["climate_point_id"]
        windows[point] = days
        deltas.update({(point, day): Decimal(drop) for day in days})

    with ZipFile(base) as original, ZipFile(variant) as changed:
        manifest = json.loads(changed.read("manifest.json"))
        if manifest["dataset_id"] != truth["dataset_id"] or "S06" not in manifest["scenarios"]:
            raise ValueError("Scenario and archive disagree")
        if any("truth" in name for name in changed.namelist()):
            raise ValueError("Offline labels are present in runtime ZIP")
        base_weather = {(row["climate_point_id"], row["local_date"]): Decimal(row["temperature_c"])
                        for row in rows(original, "weather")}
        for row in rows(changed, "weather"):
            key = row["climate_point_id"], row["local_date"]
            if Decimal(row["temperature_c"]) != base_weather.pop(key) + deltas.get(key, 0):
                raise ValueError(f"Unexpected temperature change: {key}")
        if base_weather:
            raise ValueError("Weather rows missing in the variant")

        selected_points = set(windows)
        for item in episodes:
            selected_points.add(item["control_climate_point_id"])
        office_points = {row["id"]: row["climate_point_id"] for row in rows(changed, "offices")
                         if row["climate_point_id"] in selected_points}
        comparison_days = dict(windows)
        for item in episodes:
            comparison_days[item["control_climate_point_id"]] = windows[item["climate_point_id"]]

        def heat(archive):
            for row in rows(archive, "consumption_intervals"):
                if row["resource"] != "heat":
                    continue
                point = office_points.get(row["office_id"])
                if row["local_date"] in comparison_days.get(point, ()):
                    yield (row["office_id"], row["local_date"]), Decimal(row["quantity"])

        baseline = dict(heat(original))
        increases = dict.fromkeys(windows, 0)
        controls = 0
        for key, quantity in heat(changed):
            point = office_points[key[0]]
            before = baseline.pop(key)
            if point in windows:
                if quantity <= before:
                    raise ValueError(f"No heating increase: {key}")
                increases[point] += 1
            else:
                if quantity != before:
                    raise ValueError(f"Control heating changed: {key}")
                controls += 1
        if baseline or not all(increases.values()) or not controls:
            raise ValueError("Missing treated or control heating rows")
        for table in ("incidents.csv", "work_orders.csv", "incident_events.csv", "work_events.csv"):
            if manifest["files"][table]["rows"] != 0:
                raise ValueError(f"S06 should not inject failures or work: {table}")
    return {"scenario": "S06", "clusters": len(windows), "heating_days_by_point": increases,
            "unchanged_heating_days_in_controls": controls}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("variant")
    parser.add_argument("truth", type=argparse.FileType("r", encoding="utf-8"))
    args = parser.parse_args()
    print(json.dumps(check(args.base, args.variant, json.load(args.truth)), indent=2))
