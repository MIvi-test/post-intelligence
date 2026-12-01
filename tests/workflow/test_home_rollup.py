from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from demo.home_rollup import charge_rollup


class ArchiveChargeRollupTests(TestCase):
    def test_scoped_zero_is_known_and_missing_charge_never_becomes_zero(self):
        archive = SimpleNamespace(applicability={('a', 'water'), ('b', 'water'), ('a', 'electricity')})
        month = {'period_start': '2026-09-01', 'period_end': '2026-10-01'}
        rows = [
            {**month, 'office_id': 'a', 'resource': 'water', 'amount_gross': '0.00'},
            {**month, 'office_id': 'b', 'resource': 'water', 'amount_gross': '98.00'},
        ]
        start, end = date(2026, 9, 1), date(2026, 10, 1)
        with patch('demo.home_rollup.archive_rows', return_value=rows):
            data = charge_rollup(archive, {'a'}, {'electricity', 'water'}, start, end)
        self.assertEqual(data['known_rub'], Decimal('0'))
        self.assertIsNone(data['amount_rub'])
        self.assertEqual((data['covered'], data['eligible']), (1, 2))
        self.assertEqual(data['by_resource']['water']['amount_rub'], Decimal('0'))
        self.assertIsNone(data['by_resource']['electricity']['known_rub'])
