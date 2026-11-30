import unittest

from demo.receipt_comparison import _comparison, _inputs


class ReceiptComparisonTest(unittest.TestCase):
    def setUp(self):
        self.payload = {"resource": "electricity", "start": "2026-07-01", "end": "2026-08-01",
                        "amount_basis": "variable", "quantity": "12", "amount_rub": "120",
                        "confirmed": True, "supplier": " Поставщик ", "vat_basis": "included",
                        "fixed_charge_rub": "25,50"}
        self.charge = {"unit": "kWh", "quantity": "10", "variable_charge_rub": "100.00",
                       "estimated": False, "pieces": [{"vat_included": True, "amount": "100.00"}]}

    def test_comparable_amount_and_reference_fixed_charge(self):
        inputs = _inputs(self.payload)
        self.assertEqual(inputs["supplier"], "Поставщик")
        self.assertEqual(inputs["fixed_charge_rub"], "25.5")
        result = _comparison(inputs, self.charge)
        self.assertEqual(result["quantity_delta"], "2")
        self.assertEqual(result["amount_delta_rub"], "20.00")
        self.assertEqual(result["amount_delta_percent"], "20.00")

    def test_incomparable_bases_total_and_zero(self):
        for change, reason in (({"vat_basis": "excluded"}, "vat_mismatch"),
                               ({"vat_basis": "unknown"}, "vat_unknown"),
                               ({"amount_basis": "total"}, "total_amount")):
            result = _comparison(_inputs({**self.payload, **change}), self.charge)
            self.assertEqual(result["amount_comparison_unavailable"], reason)
            self.assertIsNone(result["amount_delta_rub"])
        zero = _comparison(_inputs(self.payload), {**self.charge, "variable_charge_rub": "0"})
        self.assertEqual(zero["amount_delta_rub"], "120")
        self.assertIsNone(zero["amount_delta_percent"])

    def test_old_payload_defaults_are_safe(self):
        old = {key: value for key, value in self.payload.items() if key not in ("supplier", "vat_basis", "fixed_charge_rub")}
        self.assertEqual(_comparison(_inputs(old), self.charge)["amount_comparison_unavailable"], "vat_unknown")


if __name__ == "__main__":
    unittest.main()
