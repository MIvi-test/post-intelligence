"""Cross-check physical and financial quantities in a generated v2 release."""

import argparse
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from scripts.audit_demo_archive import rows


def check(path):
    daily_sums, hourly_sums, hours_expected = defaultdict(Decimal), defaultdict(Decimal), {}
    missing, meter_values = set(), {}
    applicable = observed = 0
    with ZipFile(path) as archive:
        offices = {row["id"] for row in rows(archive, "offices.csv")}
        meters = {row["id"]: (row["office_id"], row["resource"], row["unit"])
                  for row in rows(archive, "meters.csv")}
        tariffs = {row["id"]: row for row in rows(archive, "tariffs.csv")}
        for row in rows(archive, "electricity_hourly.csv"):
            key = row["office_id"], row["local_date"]
            if row["quantity"] != "":
                hourly_sums[key] += Decimal(row["quantity"])
            else:
                hourly_sums.setdefault(key, None)
        for row in rows(archive, "consumption_intervals.csv"):
            office, resource, day = row["office_id"], row["resource"], row["local_date"]
            meter = meters.get(row["meter_id"])
            if office not in offices or meter != (office, resource, row["unit"]):
                raise ValueError(f"{row['id']}: inconsistent office, meter or resource")
            key = row["meter_id"], day[:7]
            value = Decimal(row["quantity"]) if row["quantity"] else None
            if value is not None and (not value.is_finite() or value < 0):
                raise ValueError(f"{row['id']}: invalid quantity")
            if day >= "2026-07-01":
                applicable += 1
                observed += value is not None
            if value is None:
                missing.add(key)
            else:
                daily_sums[key] += value
            if resource == "electricity" and (office, day) in hourly_sums:
                hours_expected[(office, day)] = value
        if hours_expected != hourly_sums:
            raise ValueError("Hourly sums differ from daily electricity values")
        for row in rows(archive, "readings.csv"):
            meter = row["meter_id"]
            moment = row["local_date"]
            if meter not in meters or row["unit"] != meters[meter][2]:
                raise ValueError(f"{row['id']}: inconsistent counter")
            if (meter, moment) in meter_values:
                raise ValueError(f"{row['id']}: duplicate counter")
            value = Decimal(row["value"])
            if not value.is_finite() or value < 0:
                raise ValueError(f"{row['id']}: invalid counter")
            meter_values[meter, moment] = value
        meter_by_scope = {(office, resource): meter for meter, (office, resource, _) in meters.items()}
        charges = incomplete = 0
        for row in rows(archive, "charges.csv"):
            resource, start, end = row["resource"], row["period_start"], row["period_end"]
            meter = meter_by_scope[(row["office_id"], resource)]
            first, final = date.fromisoformat(start), date.fromisoformat(end)
            if first.day != 1 or final.day != 1 or not 27 < (final - first).days <= 31:
                raise ValueError(f"{row['id']}: invalid month")
            tariff = tariffs[row["tariff_id"]]
            if tariff["resource"] != resource or tariff["unit"] != row["unit"] or not (
                tariff["valid_from"] <= start < end <= tariff["valid_to"]
            ):
                raise ValueError(f"{row['id']}: incompatible tariff")
            volume = Decimal(row["quantity"])
            if volume < 0 or volume != meter_values[meter, end] - meter_values[meter, start]:
                raise ValueError(f"{row['id']}: monthly counter mismatch")
            subtotal = daily_sums.pop((meter, start[:7]), Decimal(0))
            partial = (meter, start[:7]) in missing
            if subtotal > volume or (not partial and subtotal != volume):
                raise ValueError(f"{row['id']}: daily to monthly balance mismatch")
            if Decimal(row["amount_gross"]) != (volume * Decimal(tariff["unit_rate"])).quantize(Decimal("0.01")):
                raise ValueError(f"{row['id']}: amount differs from tariff calculation")
            charges += 1
            incomplete += partial
        if daily_sums:
            raise ValueError("Daily volumes have no matching monthly charge")
    if not applicable or observed / applicable < 0.98:
        raise ValueError("Last-quarter applicable coverage is below 98%")
    return {"charges_checked": charges, "months_with_missing_daily_observations": incomplete,
            "hourly_days_checked": len(hourly_sums), "last_quarter_applicable": applicable,
            "last_quarter_observed": observed, "last_quarter_coverage": observed / applicable}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    print(json.dumps(check(parser.parse_args().archive), indent=2))
