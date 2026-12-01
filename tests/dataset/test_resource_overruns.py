from datetime import date
from unittest import TestCase

from dataset.generator import overruns
from dataset.generator.population import build_population


class ResourceOverrunTests(TestCase):
    def test_fault_plan_covers_all_years_and_resources(self):
        population = build_population()
        cohorts = population["private_truth"]["primary_cohort_by_office"]
        faults = []
        for number, office in enumerate(population["offices"], 1):
            if cohorts[office["id"]] != "physical":
                continue
            heating = "district" if number % 5 < 3 else "gas" if number % 5 == 3 else "electric"
            faults.extend(overruns.office_faults(number, heating))
        self.assertEqual({date.fromisoformat(item["start"]).year for item in faults}, {2023, 2024, 2025, 2026})
        self.assertEqual({item["resource"] for item in faults}, {"electricity", "water", "gas", "heat"})
        self.assertEqual({item["kind"] for item in faults}, {"strong", "drift", "chronic"})
        self.assertTrue(any(item["cause"] == "night_load" for item in faults))
