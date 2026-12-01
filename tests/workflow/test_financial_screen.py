from datetime import date
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from demo.financial_screen import _office_cost, _savings_total, assessment_status, build_financial_screen


class Archive:
    start, end = date(2024, 1, 1), date(2025, 1, 1)
    resources = {"electricity": "kWh"}
    offices = {"a": "a", "b": "b"}

    def applicable(self, resource, offices):
        return set(offices)

    def daily(self, *args):
        return []

    def evidence(self):
        return {"synthetic": True}


def assessment(work, start, end, amount, **overrides):
    return {"office_id": "a", "work_id": work, "resource": "electricity", "status": "assessed",
            "source": "approved_import", "start": start, "end": end, "variable_savings_rub": amount,
            "source_detail": {"current_tax_basis": "gross"}, **overrides}


class FinancialScreenTests(TestCase):
    def test_scoped_signed_assessments_and_known_cost_with_incomplete_coverage(self):
        analysis = {
            "days": [{"observed": 11, "expected": 10, "relative": Decimal("0.1"), "confidence": "validated_historical"}],
            "episodes": [{"estimated_cost_rub": Decimal("11")}, {"estimated_cost_rub": None}],
            "training": {}, "validation": {},
        }
        items = [
            assessment("1", "2024-01-01", "2024-02-01", "-20"),
            assessment("2", "2024-02-01", "2024-03-01", "10"),
            assessment("3", "2024-02-15", "2024-03-15", "99"),
            assessment("4", "2024-01-01", "2024-02-01", "500", office_id="b"),
            assessment("5", "2024-03-01", "2024-04-01", "900", source="synthetic"),
        ]
        with patch("demo.financial_screen.analyze_anomalies", return_value=analysis):
            result = build_financial_screen(Archive(), [{"id": "a"}, {"id": "a"}], "electricity",
                                            date(2024, 1, 1), date(2024, 4, 1), items)
        summary = result["summary"]
        self.assertEqual(summary["assessed_savings_rub"], Decimal("-20"))
        self.assertEqual(summary["assessed_works"], 1)
        self.assertEqual(summary["excluded_overlapping_assessments"], 2)
        self.assertIsNone(summary["model_cost_rub"])
        self.assertEqual(summary["comparable_days"], 1)
        self.assertEqual(summary["model_cost_known_rub"], Decimal("11"))
        self.assertEqual(len(result["offices"]), 1)
        self.assertEqual(result["assessment"]["status"], "partial")
        self.assertEqual(result["assessment"]["known_subtotal_rub"], Decimal("11"))

    def test_complete_zero_is_distinct_from_unknown_and_not_applicable(self):
        day = {"observed": 10, "expected": 10, "relative": Decimal(0), "confidence": "validated_historical"}
        complete = {"id": "a", **_office_cost({"days": [day], "episodes": []}, 1)}
        unknown = {"id": "b", **_office_cost({"days": [], "episodes": []}, 1)}
        skipped = {"id": "c", **_office_cost(None, 1)}
        self.assertEqual(assessment_status([complete])["total_rub"], Decimal(0))
        self.assertEqual(assessment_status([unknown])["status"], "unavailable")
        self.assertIsNone(assessment_status([unknown])["known_subtotal_rub"])
        self.assertEqual(assessment_status([skipped])["status"], "not_applicable")
        mixed = assessment_status([complete, unknown, skipped])
        self.assertEqual(mixed["status"], "partial")
        self.assertEqual(mixed["known_subtotal_rub"], Decimal(0))
        self.assertIsNone(mixed["total_rub"])
        self.assertEqual(mixed["missing_offices"], ["b"])

    def test_zero_usage_matches_validated_zero_baseline(self):
        day = {"observed": 0, "expected": 0, "relative": None, "confidence": "validated_historical"}
        result = _office_cost({"days": [day], "episodes": []}, 1)
        self.assertEqual(result["comparable_days"], 1)
        self.assertEqual(result["model_cost_rub"], Decimal(0))

    def test_zero_baseline_cannot_count_as_comparable_for_financial_total(self):
        analysis = {
            "days": [{"observed": 10, "expected": 0, "relative": None, "confidence": "validated_historical"}],
            "episodes": [],
        }
        result = _office_cost(analysis, 1)
        self.assertEqual(result["comparable_days"], 0)
        self.assertIsNone(result["model_cost_rub"])

    def test_unpriced_assessment_and_mixed_tax_bases_do_not_produce_complete_total(self):
        items = [
            assessment("1", "2024-01-01", "2024-02-01", "10"),
            assessment("2", "2024-02-01", "2024-03-01", None),
            assessment("3", "2024-03-01", "2024-04-01", "-4",
                       source_detail={"current_tax_basis": "net"}),
        ]
        costs = lambda *args: {"a": {"applicable": False, "model_cost_rub": None,
                                      "model_cost_known_rub": Decimal(0), "comparable_days": 0,
                                      "eligible_days": 0, "episodes": []}}
        result = build_financial_screen(Archive(), [{"id": "a"}], "electricity",
                                        date(2024, 1, 1), date(2024, 4, 1), items, load_costs=costs)
        summary = result["summary"]
        self.assertIsNone(summary["assessed_savings_rub"])
        self.assertIsNone(summary["assessed_savings_known_rub"])
        self.assertEqual(summary["assessed_savings_by_tax_basis"], {"gross": Decimal(10), "net": Decimal(-4)})
        self.assertEqual(summary["unpriced_assessments"], 1)
        self.assertEqual(summary["assessed_works"], 3)

    def test_legacy_basis_and_incomplete_subtotal(self):
        archive = Archive()
        archive.rates = {"t": {"vat_mode": "gross"}}
        entries = [
            (None, None, {"source_detail": {"current_tariff_ids": ["t"]}}, Decimal("-5")),
            (None, None, {"source_detail": {}}, None),
        ]
        result = _savings_total(entries, archive)
        self.assertIsNone(result["assessed_savings_rub"])
        self.assertEqual(result["assessed_savings_known_rub"], Decimal("-5"))
        self.assertEqual(result["unpriced_assessments"], 1)

    def test_all_resources_aggregate_money_and_keep_units_in_details(self):
        archive = Archive()
        archive.resources = {"electricity": "kWh", "water": "m3"}
        start = date(2024, 1, 1)
        end = date(2024, 1, 2)

        def costs(ids, resource, *_):
            amount = Decimal(10 if resource == "electricity" else 20)
            return {office_id: {
                "applicable": True, "model_cost_rub": amount, "model_cost_known_rub": amount,
                "comparable_days": 1, "eligible_days": 1, "expenses_rub": Decimal(100),
                "episodes": [{"estimated_cost_rub": amount, "evidence": ["spike"]}],
            } for office_id in ids}

        report = build_financial_screen(archive, [{"id": "a", "region_id": "r"}], "all",
                                        start, end, [], load_costs=costs)

        self.assertEqual(report["summary"]["model_cost_rub"], Decimal(30))
        self.assertEqual(report["summary"]["loss_share"], Decimal("0.15"))
        self.assertEqual(report["distribution"]["regions"], {"r": Decimal(30)})
        self.assertEqual({row["unit"] for row in report["offices"]}, {"m3", "kWh"})
        self.assertIsNone(report["unit"])
