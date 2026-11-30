from unittest import TestCase

from demo.office_registry import _schedule_fields


class RegistryScheduleTest(TestCase):
    def test_legacy_is_conservative_and_preserved_by_caller(self):
        self.assertIsNone(_schedule_fields({"schedule": "09:00–18:00"})[0])
        weekly, _ = _schedule_fields({"schedule": "Ежедневно 09:00–18:00"})
        self.assertEqual(len(weekly), 7)
        self.assertEqual(weekly[0][0]["start"], "09:00")

    def test_overnight_and_exception_conflicts(self):
        night = {"start": "22:00", "end": "02:00", "next_day": True}
        weekly = [[night], [], [], [], [], [], []]
        self.assertEqual(_schedule_fields({"weekly_schedule": weekly})[0], weekly)
        with self.assertRaises(ValueError):
            _schedule_fields({"weekly_schedule": weekly, "schedule_exceptions": [
                {"date": "2026-12-01", "intervals": [{"start": "01:00", "end": "03:00", "next_day": False}]}
            ]})
        with self.assertRaises(ValueError):
            _schedule_fields({"weekly_schedule": [[night], [{"start": "01:00", "end": "03:00", "next_day": False}], [], [], [], [], []]})

    def test_break_and_full_day(self):
        weekly = [[{"start": "09:00", "end": "12:00", "next_day": False},
                   {"start": "13:00", "end": "18:00", "next_day": False}]] + [[] for _ in range(6)]
        self.assertEqual(_schedule_fields({"weekly_schedule": weekly})[0], weekly)
        weekly[0] = [{"start": "00:00", "end": "00:00", "next_day": True}]
        self.assertEqual(_schedule_fields({"weekly_schedule": weekly})[0], weekly)
