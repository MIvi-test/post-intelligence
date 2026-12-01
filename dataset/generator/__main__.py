"""Generate the deterministic PEI v2 archive for local deployment."""

import argparse
import csv
import hashlib
import json
import math
from collections import defaultdict
from contextlib import ExitStack
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
from zoneinfo import ZoneInfo

from dataset.generator import cold_waves, overruns
from dataset.generator.population import AS_OF, DATASET_ID, END_DATE_EXCLUSIVE, SEED, START_DATE, build_population

ROOT = Path(__file__).resolve().parents[2]
START, END = date.fromisoformat(START_DATE), date.fromisoformat(END_DATE_EXCLUSIVE)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
HOUR_START = date(2026, 4, 1)
UNITS = {"electricity": "kWh", "heat": "Gcal", "water": "m3", "gas": "m3", "sewer": "m3"}
BASE_RATES = {"electricity": 8, "heat": 2350, "water": 45, "gas": 7, "sewer": 37}
SEASONS = {"northern": (2, 15), "continental": (5, 21), "temperate": (8, 15), "southern": (13, 13)}
# Approximate regional anchors. All generated asset locations are synthetic.
ANCHORS = [(55.75, 37.6), (55.9, 38), (59.95, 30.8), (58.52, 31.28), (57.82, 28.33),
           (57.63, 39.9), (64.54, 40.55), (68.96, 33.08), (59.22, 39.9), (56.33, 44),
           (55.79, 49.12), (56.85, 53.2), (56.84, 60.6), (55.16, 61.4), (57.15, 65.5),
           (54.99, 73.37), (55.03, 82.92), (56.01, 92.87), (47.24, 39.7), (45.04, 38.98)]


def timestamp(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def scaled(value):
    return round(max(0, value) * 1_000_000)


def quantity(microunits):
    return f"{microunits // 1_000_000}.{microunits % 1_000_000:06d}"


def temperature_series(rng, climate, days):
    mean, amplitude = SEASONS[climate]
    noise = 0.0
    values = {}
    for day in days:
        noise = 0.72 * noise + rng.gauss(0, 1.8)
        values[day] = round(mean - amplitude * math.cos((day.timetuple().tm_yday - 20) * 2 * math.pi / 365.25) + noise, 2)
    return values


def observations(population, emit, episodes=(), *, overrun_truth=None):
    rng = Random(SEED)
    days = [START + i * DAY for i in range((END - START).days)]
    regions = {row["id"]: row for row in population["regions"]}
    anchors = dict(zip(regions, ANCHORS, strict=True))
    rates, temperatures = {}, {}
    for resource, unit in UNITS.items():
        emit("resource_types", resource, name=resource, unit=unit,
             parent_resource_id="water" if resource == "sewer" else "",
             accounting_role="derived_resource" if resource == "sewer" else "purchased_resource")
    for index, (region_id, region) in enumerate(regions.items()):
        emit("regions", region_id, name=region["name"])
        contractor = f"{region_id}.contractor"
        emit("contractors", contractor, region_id=region_id, name=f"Учебный подрядчик {region['name']}",
             sla_response_hours=6, sla_restoration_hours=24)
        for crew in range(3):
            lat, lon = anchors[region_id]
            emit("crews", f"{region_id}.crew{crew + 1}", region_id=region_id, contractor_id=contractor,
                 skills="electrical|heating|plumbing", depot_lat=lat, depot_lon=lon,
                 work_schedule="08:00–17:00", cost_per_hour_rub=1100 + 25 * index,
                 sla_response_hours=6, timezone=region["timezone"])
        for resource, unit in UNITS.items():
            supplier = f"{region_id}.{resource}"
            emit("suppliers", supplier, region_id=region_id, resource=resource, name=f"Учебный поставщик {resource}")
            for year in range(2023, 2027):
                left = max(START, date(year, 1, 1))
                right = min(END, date(year + 1, 1, 1))
                rate = Decimal(str(BASE_RATES[resource])) * (Decimal(100 + index * 2 + (year - 2023) * 6) / 100)
                rate = rate.quantize(Decimal("0.01"))
                tariff = f"{supplier}.{year}"
                rates[(region_id, resource, year)] = (tariff, rate)
                emit("tariffs", tariff, region_id=region_id, supplier_id=supplier, resource=resource, unit=unit,
                     valid_from=left, valid_to=right, unit_rate=rate, fixed_rate=0, vat_mode="gross_assumed",
                     component_type="variable", pricing_category="demo_business", currency="RUB", source="synthetic_model")
    for point in population["climate_points"]:
        point_id, region_id = point["id"], point["region_id"]
        temperatures[point_id] = temperature_series(rng, point["climate"], days)
    cold_waves.apply(temperatures, episodes)
    for point in population["climate_points"]:
        point_id, region_id = point["id"], point["region_id"]
        lat, lon = anchors[region_id]
        emit("climate_points", point_id, region_id=region_id, latitude=lat, longitude=lon,
             timezone=regions[region_id]["timezone"])
        for day, temp in temperatures[point_id].items():
            emit("weather", f"{point_id}/{day}", climate_point_id=point_id, local_date=day, temperature_c=temp,
                 source="synthetic_seasonal_ar1", quality="modeled", hdd18=round(max(0, 18 - temp), 2),
                 cdd22=round(max(0, temp - 22), 2))
    for group in population["clusters"]:
        emit("office_groups", group["id"], name=f"{regions[group['region_id']]['name']} · {group['id'].rsplit('-', 1)[-1]}",
             region_id=group["region_id"], climate_point_id=group["climate_point_id"], type="territorial")
    office_rows = population["offices"]
    hourly = set(rng.sample([row["id"] for row in office_rows], 120))
    cohorts = population["private_truth"]["primary_cohort_by_office"]
    for number, office in enumerate(office_rows, 1):
        write_office(emit, rng, office, number, cohorts[office["id"]], office["id"] in hourly,
                     days, rates, anchors, temperatures, overrun_truth=overrun_truth)


def write_office(emit, rng, office, number, cohort, hourly, days, rates, anchors, temperatures,
                 *, overrun_truth=None):
    office_id = f"V2-OPS-{number:04d}"
    region, group, point = office["region_id"], office["cluster_id"], office["climate_point_id"]
    tz = ZoneInfo(office["timezone"])
    moments = {day: datetime.combine(day, time(), tz).astimezone(timezone.utc) for day in (*days, END)}
    area, staff = office["area_m2"], office["workplaces"]
    heat = "district" if number % 5 < 3 else "gas" if number % 5 == 3 else "electric"
    applicable = ["electricity", "water", "sewer"]
    if heat == "district":
        applicable.append("heat")
    if heat == "gas":
        applicable.append("gas")
    lat, lon = anchors[region]
    emit("offices", office_id, code=office_id, external_id=office_id, source_system="pei_demo_v2", region_id=region,
         group_id=group, climate_point_id=point, name=f"Учебное ОПС {number:04d}",
         address_label=f"Синтетический объект {region} / {number:04d}",
         lat=round(lat + rng.uniform(-0.2, 0.2), 6), lon=round(lon + rng.uniform(-0.3, 0.3), 6),
         timezone=office["timezone"], type=office["type"], area_m2=area, heated_area_m2=round(area * .92, 2),
         floors=1 if area < 180 else 2, ownership="lease" if number % 3 else "owned", heating_type=heat,
         status="active", schedule="1-5 08:00–17:00", workstations=staff, water_connection=1, sewer_connection=1,
         gas_connection=int(heat == "gas"))
    zone = f"{office_id}/hall"
    emit("zones", zone, office_id=office_id, type="public", area_m2=area)
    for k in range(20):
        kind = ("lighting", "ventilation", "ups", "pump", "computer")[k % 5]
        life = (8, 12, 9, 15, 6)[k % 5]
        band = rng.choices([(0, .25), (.25, .65), (.65, 1), (1, 1.3)], weights=[30, 40, 25, 5])[0]
        installed = date.fromisoformat(AS_OF) - timedelta(days=round(rng.uniform(*band) * life * 365.25))
        emit("assets", f"{office_id}/asset/{k}", office_id=office_id, zone_id=zone, type=kind, quantity=staff if k % 5 == 0 else 1,
             risk_unit="physical_unit" if k % 5 == 0 else "assembly", installed_at=installed,
             lifetime_years=life, power_w=(32, 500, 60, 120, 45)[k % 5],
             power_basis="electrical_input", criticality=("medium", "high", "low")[k % 3], status="active",
             replacement_cost_rub=3000 + 1100 * k + 40 * staff, ownership="owned", resource="electricity")
    meters = {}
    readings = defaultdict(int)
    monthly = defaultdict(int)
    for resource in applicable:
        emit("office_resources", f"{office_id}/{resource}", office_id=office_id, resource=resource, payer="office",
             billing_mode="direct", allocation_method="synthetic_observation", metered=1)
        meter = f"{office_id}/{resource}/meter"
        meters[resource] = meter
        emit("meters", meter, office_id=office_id, resource=resource, unit=UNITS[resource], serial=f"SN-{meter}",
             multiplier=1, installed_at=timestamp(moments[START]), aggregation_role="primary", billing_mode="direct")
        emit_reading(emit, meter, START, moments[START], 0, UNITS[resource])
    if number % 10 == 0:
        capex = Decimal(12000 + int(area) * 90)
        gross = Decimal(6500 + int(area) * 120)
        opex = Decimal(400 + staff * 35)
        emit("portfolio_catalog", f"{office_id}/lighting", office_id=office_id, resource="electricity",
             title="Модернизация освещения", capex_rub=capex, annual_gross_savings_rub=gross,
             annual_incremental_opex_rub=opex, annual_net_savings_rub=gross - opex,
             overlap_key=f"{office_id}/electricity", mandatory="false",
             estimation_method="synthetic_engineering_assumption", source_id="synthetic_v2_generator")
    fault_start = date(2026, 7, 15) + timedelta(days=number % 53)
    fault_length = 8 + number % 5
    faults_by_day = defaultdict(list)
    if overrun_truth is not None and cohort == "physical":
        faults = overruns.office_faults(number, heat)
        overrun_truth["episodes"].extend(faults)
        for fault in faults:
            left = date.fromisoformat(fault["start"])
            right = date.fromisoformat(fault["end_exclusive"])
            for offset in range((right - left).days):
                faults_by_day[left + offset * DAY].append(fault)
    if overrun_truth is not None and cohort == "control":
        overrun_truth["controls"].append(office_id)
    noise = rng.uniform(.86, 1.18)
    stamps = {day: timestamp(moment) for day, moment in moments.items()}
    for day in days:
        open_hours = office["hours_open_day"] if day.weekday() < 5 else 0
        event = 0 <= (day - fault_start).days < fault_length
        visitors = round(office["visitors_open_day"] * rng.uniform(.81, 1.19)) if open_hours else 0
        if cohort == "explainable" and event:
            visitors = round(visitors * 1.45)
        emit("office_day", f"{office_id}/{day}", office_id=office_id, local_date=day, open_hours=open_hours,
             visitor_count=visitors, staff_count=staff if open_hours else 0,
             closure_reason="" if open_hours else "weekend_schedule")
        temp = temperatures[point][day]
        heat_load = area * max(0, 18 - temp) * .0216 * noise
        electricity = ((area * .027 + staff * .19) * 24 + (.065 * staff + .003 * area) * open_hours
                       + .008 * visitors + max(0, temp - 22) * open_hours * area * .0018) * noise
        electricity += heat_load / .86 if heat == "electric" else 0
        water = (.05 + .011 * staff + .006 * visitors) * noise
        if overrun_truth is None and cohort == "physical" and event:
            if number % 2:
                electricity += 8 + area * .20
            else:
                water += .65 + area * .025
        values = { "electricity": scaled(electricity), "water": scaled(water), "sewer": scaled(water * .94),
                   "heat": scaled(heat_load * .000859845), "gas": scaled(heat_load / 8.6)}
        night_extra = 0
        for fault in faults_by_day.get(day, ()):
            resource = fault["resource"]
            extra = scaled(overruns.extra_use(fault, day, area, heat_load))
            values[resource] += extra
            if resource == "water":
                values["sewer"] += round(extra * .94)
            if fault["cause"] == "night_load":
                night_extra += extra
        for resource in applicable:
            amount = values[resource]
            reading_quality = "missing" if cohort == "data_quality" and event and resource == "electricity" else "modeled"
            tariff_id, rate = rates[(region, resource, day.year)]
            right = moments[day + DAY]
            emit("consumption_intervals", f"{office_id}/{resource}/{day}", office_id=office_id,
                 meter_id=meters[resource], resource=resource, start=stamps[day], end=stamps[day + DAY], local_date=day,
                 quantity=quantity(amount) if reading_quality != "missing" else "", unit=UNITS[resource],
                 quality=reading_quality, method="synthetic_physical_model", tariff_id=tariff_id)
            # A missing inspection interval does not erase the independent cumulative counter.
            monthly[resource] += amount
            if (day + DAY).day == 1:
                close_month(emit, office_id, resource, meters[resource], day, right, tariff_id, rate,
                            monthly[resource], readings[resource] + monthly[resource])
                readings[resource] += monthly.pop(resource)
        if hourly and day >= HOUR_START:
            write_hours(emit, office_id, meters["electricity"], day, moments[day], moments[day + DAY], tz,
                        values["electricity"], open_hours, rates[(region, "electricity", day.year)][0],
                        cohort == "data_quality" and event, night_extra=night_extra)


def emit_reading(emit, meter, day, at, amount, unit):
    emit("readings", f"{meter}/{day}", meter_id=meter, measured_at=timestamp(at), local_date=day,
         value=quantity(amount), unit=unit, quality="synthetic_meter", status="confirmed", source="synthetic_counter", revision=1)


def close_month(emit, office_id, resource, meter, day, right, tariff, rate, monthly, cumulative):
    first, end = day.replace(day=1), day + DAY
    unit = UNITS[resource]
    amount = (Decimal(monthly) / 1_000_000 * rate).quantize(Decimal("0.01"))
    emit("charges", f"{office_id}/{resource}/{first}", office_id=office_id, resource=resource,
         period_start=first, period_end=end, quantity=quantity(monthly), unit=unit, tariff_id=tariff,
         amount_gross=amount, billing_status="accrued")
    emit_reading(emit, meter, end, right, cumulative, unit)


def write_hours(emit, office_id, meter, day, left, right, tz, total, opened, tariff, missing, *, night_extra=0):
    hours = int((right - left) / HOUR)
    weights = [3 if 8 <= (left + HOUR * index).astimezone(tz).hour < 8 + opened else 1 for index in range(hours)]
    summed = sum(weights)
    closed = weights.count(1)
    night_per_hour = night_extra // closed if closed else 0
    base = total - night_extra
    remainder = total
    for index, weight in enumerate(weights):
        amount = base * weight // summed if index < hours - 1 else remainder
        if index < hours - 1 and weight == 1:
            amount += night_per_hour
        remainder -= amount
        emit("electricity_hourly", f"{office_id}/electricity/{day}/{index}", office_id=office_id, meter_id=meter,
             resource="electricity", start=timestamp(left + HOUR * index), end=timestamp(left + HOUR * (index + 1)),
             local_date=day, quantity="" if missing else quantity(amount), unit="kWh",
             quality="missing" if missing else "modeled", method="weighted_hourly_distribution", tariff_id=tariff)


def make_dataset(target, template, *, cold_wave=False, resource_overruns=False, truth_path=None):
    if cold_wave and resource_overruns:
        raise ValueError("Выберите один вариант архива.")
    if (cold_wave or resource_overruns) != (truth_path is not None):
        raise ValueError("Для варианта со сценариями укажите отдельный путь к офлайн-разметке.")
    if truth_path is not None and truth_path.resolve() in (target.resolve(), template.resolve()):
        raise ValueError("Разметку нужно сохранить отдельно от архивов.")
    if (cold_wave or resource_overruns) and target.resolve() == (ROOT / "dataset" / f"{DATASET_ID}.zip").resolve():
        raise ValueError("Используйте отдельный ZIP для варианта с холодовой волной.")
    dataset_id = overruns.RELEASE_ID if resource_overruns else cold_waves.RELEASE_ID if cold_wave else DATASET_ID
    overrun_truth = {"dataset_id": dataset_id, "episodes": [], "controls": []} if resource_overruns else None
    episodes = cold_waves.plan() if cold_wave else ()
    population = build_population()
    headers = {}
    with ZipFile(template) as fixture:
        for name in fixture.namelist():
            if name.endswith(".csv") and name not in {"ground_truth.csv", "raw_readings.csv"}:
                with fixture.open(name) as stream:
                    headers[name[:-4]] = next(csv.reader([stream.readline().decode("utf-8-sig")]))
    headers["offices"].append("climate_point_id")
    headers["assets"].append("risk_unit")
    headers["portfolio_catalog"] = [
        "id", "dataset_id", "is_synthetic", "provenance", "office_id", "resource", "title",
        "capex_rub", "annual_gross_savings_rub", "annual_incremental_opex_rub", "annual_net_savings_rub",
        "overlap_key", "mandatory", "estimation_method", "source_id",
    ]
    counts = defaultdict(int)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="pei-v2-", dir=target.parent) as temp:
        folder = Path(temp)
        with ExitStack() as stack:
            tables = {}
            for name, columns in sorted(headers.items()):
                stream = stack.enter_context((folder / f"{name}.csv").open("w", encoding="utf-8", newline=""))
                tables[name] = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                tables[name].writeheader()

            def emit(table, row_id, **values):
                tables[table].writerow({"id": row_id, "dataset_id": dataset_id,
                                      "is_synthetic": "true", "provenance": "synthetic_v2", **values})
                counts[table] += 1

            observations(population, emit, episodes, overrun_truth=overrun_truth)
        files = {}
        output = folder / "release.zip"
        with ZipFile(output, "w", allowZip64=True) as archive:
            for name in sorted(headers):
                filename = f"{name}.csv"
                entry = ZipInfo(filename)
                entry.compress_type = ZIP_DEFLATED
                digest = hashlib.sha256()
                with (folder / filename).open("rb") as stream, archive.open(entry, "w", force_zip64=True) as dest:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
                        dest.write(block)
                files[filename] = {"sha256": digest.hexdigest(), "rows": counts[name],
                                   "schema": "pei-v2-demo-compat/1", "source": "synthetic_v2_generator"}
            manifest = {
                **population["metadata"], "dataset_schema_version": 2, "synthetic": True,
                "generator_version": "pei-v2-energy/1", "snapshot_date": AS_OF,
                "created_at": END_DATE_EXCLUSIVE + "T00:00:00Z", "currency": "RUB",
                "reference_versions": {"csv_header_fixture": "pei-demo-2026q3-v1"},
                "primary_schedule": "modelled weekday schedule", "sources": {"all": "synthetic_v2_generator"},
                "assumptions": ["Synthetic postal network and economy", "Regional weather with seasonal AR(1) noise",
                                "Open-day visitor effects and temperature-dependent heating",
                                "Scenario labels are excluded from runtime exports"],
                "scenarios": ["S01", "S02", "S04", "S09", "S17", "S26", "S34"], "files": files,
            }
            if cold_wave:
                manifest["dataset_id"] = dataset_id
                manifest["generator_version"] = "pei-v2-energy/1-cold-wave"
                manifest["scenarios"].append("S06")
            if resource_overruns:
                manifest["dataset_id"] = dataset_id
                manifest["generator_version"] = "pei-v2-energy/2-overruns"
            archive.writestr(ZipInfo("manifest.json"), json.dumps(manifest, ensure_ascii=False, sort_keys=True))
        output.replace(target)
    if truth_path is not None:
        truth_path.parent.mkdir(parents=True, exist_ok=True)
        truth_path.write_text(json.dumps(overrun_truth or {"dataset_id": dataset_id, "episodes": episodes}, indent=2) + "\n",
                              encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dataset/pei-demo-2026q3-v2.zip")
    parser.add_argument("--template", type=Path, default=ROOT / "dataset/pei-demo-2026q3-v1.zip")
    parser.add_argument("--cold-wave", action="store_true")
    parser.add_argument("--resource-overruns", action="store_true")
    parser.add_argument("--truth-output", type=Path)
    args = parser.parse_args()
    result = make_dataset(args.output, args.template, cold_wave=args.cold_wave, resource_overruns=args.resource_overruns,
                          truth_path=args.truth_output)
    print(json.dumps({"dataset_id": result["dataset_id"], "files": {name: info["rows"] for name, info in result["files"].items()}},
                     ensure_ascii=False, indent=2))
