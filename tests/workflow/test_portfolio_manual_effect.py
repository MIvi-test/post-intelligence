import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from demo.energy_web import WebDemo


class ManualPortfolioEffectTest(unittest.TestCase):
    def test_negative_effect_is_saved_and_invalid_precision_rejected(self):
        connection = MagicMock()
        database = MagicMock()
        database.connect.return_value.__enter__.return_value = connection
        web = SimpleNamespace(offices=[{"id": "office-1"}], database=database,
                              _simulation_owner=lambda: "owner")
        payload = {"office_id": "office-1", "title": "Мера", "resource": "heat",
                   "capex_rub": "100.00", "annual_net_savings_rub": "-12.50"}

        WebDemo.save_portfolio_measure(web, payload)
        self.assertEqual(connection.execute.call_args.args[1][-1], "-12.50")
        with self.assertRaises(ValueError):
            WebDemo.save_portfolio_measure(web, {**payload, "annual_net_savings_rub": "-12.501"})


if __name__ == "__main__":
    unittest.main()
