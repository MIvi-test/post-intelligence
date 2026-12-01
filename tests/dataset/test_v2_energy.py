from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from random import Random
from unittest import TestCase

from dataset.generator.__main__ import BASE_RATES, END, START, write_office
from dataset.generator.population import build_population


class EnergyFixtureTests(TestCase):
    def test_hourly_monthly_and_counter_balances(self):
        office = build_population()["offices"][0]
        rows = defaultdict(list)

        def emit(table, row_id, **values):
            rows[table].append(values)

        days = [START + timedelta(days=index) for index in range((END - START).days)]
        region = office["region_id"]
        rates = {(region, resource, year): (f"{resource}/{year}", Decimal(rate))
                 for resource, rate in BASE_RATES.items() for year in range(2023, 2027)}
        write_office(emit, Random(42), office, 1, "control", True, days, rates,
                     {region: (55, 37)}, {office["climate_point_id"]: dict.fromkeys(days, 8)})
        measured = defaultdict(Decimal)
        for row in rows["electricity_hourly"]:
            measured[row["local_date"]] += Decimal(row["quantity"])
        meters = defaultdict(Decimal)
        for row in rows["consumption_intervals"]:
            day = row["local_date"]
            if row["resource"] == "electricity" and day >= date(2026, 4, 1):
                self.assertEqual(measured[day], Decimal(row["quantity"]))
            meters[(row["resource"], day.replace(day=1))] += Decimal(row["quantity"])
        self.assertEqual(len(measured), 183)
        for row in rows["charges"]:
            volume = meters[(row["resource"], row["period_start"])]
            self.assertEqual(Decimal(row["quantity"]), volume)
            self.assertEqual(Decimal(row["amount_gross"]),
                             (volume * BASE_RATES[row["resource"]]).quantize(Decimal("0.01")))
        for row in rows["meters"]:
            readings = [item for item in rows["readings"] if item["meter_id"] == row["serial"][3:]]
            self.assertEqual(len(readings), 37)
            total = sum(value for (resource, _), value in meters.items() if resource == row["resource"])
            self.assertEqual(Decimal(readings[-1]["value"]) - Decimal(readings[0]["value"]), total)
