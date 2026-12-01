from datetime import date, timedelta
from unittest import TestCase

from scripts.compare_daily_detectors import summarize_coverage
from backend.analytics.validation import comparable_daily_day, _case


class ComparisonCoverageTests(TestCase):
    def test_missing_or_low_confidence_days_are_not_clean_no_alerts(self):
        comparable = {"confidence": "validated_historical", "observed": 1, "expected": 1, "relative": 0}
        missing = {"confidence": "validated_historical", "observed": None, "expected": 1, "relative": 0}
        low = {"confidence": "low", "observed": 1, "expected": 1, "relative": 0}
        zero_baseline = {"confidence": "validated_historical", "observed": 1, "expected": 0, "relative": None}
        reports = [{"days": [comparable, comparable], "episodes": []},
                   {"days": [comparable, missing], "episodes": []},
                   {"days": [comparable, low], "episodes": [{"id": "e"}]},
                   {"days": [comparable, zero_baseline], "episodes": []}]
        start = date(2026, 1, 1)
        result = summarize_coverage(reports, start, start + timedelta(days=2))
        self.assertEqual(result["comparable_days"], 5)
        self.assertEqual(result["expected_days"], 8)
        self.assertEqual(result["full_coverage_offices"], 1)
        self.assertEqual(result["incomplete_coverage_offices"], 3)
        self.assertEqual(result["no_episode_full_coverage"], 1)
        self.assertEqual(result["no_episode_incomplete_coverage"], 2)

    def test_zero_baseline_is_insufficient_for_labeled_no_alert(self):
        day = {"confidence": "validated_historical", "observed": 1,
               "expected": 0, "relative": None}
        start = date(2026, 1, 1)
        row = {"scenario_id": "clean_control", "office_id": "A", "detection_expected": "no"}
        case = _case(row, "electricity", "daily", start, start + timedelta(days=1),
                     int(comparable_daily_day(day)), [])
        self.assertEqual(case["status"], "insufficient_coverage")
