from datetime import date
from decimal import Decimal
from unittest.mock import patch

from demo.financial_screen import build_financial_screen


class Archive:
    start, end = date(2024, 1, 1), date(2025, 1, 1)
    resources = {"electricity": "kWh"}
    offices = {"a": "a", "b": "b"}
    def applicable(self, resource, offices): return set(offices)
    def daily(self, *args): return []
    def evidence(self): return {"synthetic": True}


def assessment(work, start, end, amount, **overrides):
    return {"office_id": "a", "work_id": work, "resource": "electricity", "status": "assessed",
            "source": "approved_import", "start": start, "end": end, "variable_savings_rub": amount, **overrides}


def test_scope_overlap_signed_and_incomplete_model():
    analysis = {"days": [{"observed": 1, "confidence": "validated_historical"}], "episodes": [],
                "training": {}, "validation": {}}
    items = [assessment("1", "2024-01-01", "2024-02-01", "-20"),
             assessment("2", "2024-02-01", "2024-03-01", "10"),
             assessment("3", "2024-02-15", "2024-03-15", "99"),
             assessment("4", "2024-01-01", "2024-02-01", "500", office_id="b"),
             assessment("5", "2024-03-01", "2024-04-01", "900", source="synthetic")]
    with patch("demo.financial_screen.analyze_anomalies", return_value=analysis):
        result = build_financial_screen(Archive(), [{"id": "a"}, {"id": "a"}], "electricity",
                                        date(2024, 1, 1), date(2024, 4, 1), items)
    assert result["summary"]["assessed_savings_rub"] == Decimal("-20")
    assert result["summary"]["assessed_works"] == 1
    assert result["summary"]["excluded_overlapping_assessments"] == 2
    assert result["summary"]["model_cost_rub"] is None
    assert len(result["offices"]) == 1
