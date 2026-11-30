from datetime import date
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from demo.financial_screen import build_financial_screen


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
            "source": "approved_import", "start": start, "end": end, "variable_savings_rub": amount, **overrides}


class FinancialScreenTests(TestCase):
    def test_scoped_signed_assessments_and_known_cost_with_incomplete_coverage(self):
        analysis = {
            "days": [{"observed": 1, "confidence": "validated_historical"}],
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
        self.assertEqual(summary["model_cost_known_rub"], Decimal("11"))
        self.assertEqual(len(result["offices"]), 1)
