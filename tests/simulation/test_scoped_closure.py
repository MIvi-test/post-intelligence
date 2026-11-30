import unittest
from datetime import date
from decimal import Decimal

from demo.scoped_closure import compare_scoped_closure


class Archive:
    start = date(2026, 1, 1)
    end = date(2026, 1, 3)
    manifest = {"dataset_id": "test-archive"}
    offices = {"A": object(), "B": object()}

    def __init__(self):
        self.rows = {(office, day): (Decimal("8"), visitors) for office, visitors in (("A", 20), ("B", 10))
                     for day in ("2026-01-01", "2026-01-02")}

    def _calendar(self, ids, first, last):
        return {key: value for key, value in self.rows.items() if key[0] in ids and first <= key[1] < last}


class ScopedClosureTest(unittest.TestCase):
    def setUp(self):
        self.archive = Archive()
        self.payload = {"office": "A", "start": "2026-01-01", "end": "2026-01-03",
                        "operators": 2, "service_per_hour": 4, "shares": {"B": 0.75}}

    def test_comparison_uses_selected_archive_totals_and_assumptions(self):
        result = compare_scoped_closure(self.archive, ["A", "B"], self.payload)
        self.assertEqual(result["baseline"]["cascade"]["visits"], {"A": 40, "B": 20})
        self.assertEqual(result["variant"]["cascade"]["visits"], {"A": 0, "B": 50})
        self.assertEqual(result["variant"]["cascade"]["lost_or_deferred"], 10)
        self.assertAlmostEqual(result["variant"]["offices"]["B"]["customer_queue"]["metrics"]["rho"]["value"], 50 / 128)
        self.assertEqual(result["scope_metadata"]["office_ids"], ["A", "B"])

    def test_missing_data_or_unselected_target_is_not_fabricated(self):
        del self.archive.rows[("B", "2026-01-01")]
        with self.assertRaisesRegex(ValueError, "отсутствуют"):
            compare_scoped_closure(self.archive, ["A", "B"], self.payload)
        with self.assertRaisesRegex(ValueError, "области"):
            compare_scoped_closure(self.archive, ["A"], self.payload)
        with self.assertRaises(ValueError):
            compare_scoped_closure(self.archive, ["A", "B"], {**self.payload, "operators": 0})


if __name__ == "__main__":
    unittest.main()
