from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from unittest import TestCase

from backend.analytics.model import HourlyObservation
from backend.analytics.night import detect_night_overuse


def _day(day, closed, *, daytime=10, omit=None):
    midnight = datetime.combine(day, time.min, timezone.utc)
    for hour in range(24):
        if hour == omit:
            continue
        start = midnight + timedelta(hours=hour)
        opened = 8 <= hour < 16
        yield HourlyObservation(
            office_id="a", day=day, start=start, end=start + timedelta(hours=1),
            quantity=Decimal(daytime if opened else closed), unit="kWh", is_open=opened,
            quality="modeled", unit_rate=Decimal(2), tariff_id="tariff",
        )


class NightAnalyticsTest(TestCase):
    def test_consecutive_night_overuse_excludes_open_hours_and_look_ahead(self):
        readings = [
            *_day(date(2026, 1, 1), 1),
            *_day(date(2026, 1, 2), 1),
            *_day(date(2026, 1, 3), 2),
            *_day(date(2026, 1, 4), 2),
            *_day(date(2026, 1, 5), 1, daytime=1000),
            *_day(date(2026, 1, 6), 100),
        ]
        result = detect_night_overuse(
            readings, office_id="a", timezone_name="UTC",
            start=date(2026, 1, 3), end=date(2026, 1, 6),
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["episodes"]), 1)
        episode = result["episodes"][0]
        self.assertEqual((episode.start, episode.end_exclusive), (date(2026, 1, 3), date(2026, 1, 5)))
        self.assertEqual(episode.status, "resolved")
        self.assertEqual(episode.extra_quantity, Decimal(32))
        self.assertEqual(episode.extra_cost_rub, Decimal(64))
        self.assertEqual(result["days"][-1].expected_quantity, Decimal(16))
        self.assertEqual(result["days"][-1].status, "normal")

    def test_missing_hour_cannot_create_an_episode(self):
        start, end = date(2026, 1, 3), date(2026, 1, 4)
        kwargs = dict(office_id="a", timezone_name="UTC", start=start, end=end, consecutive_days=1)
        absent = detect_night_overuse([], **kwargs)
        self.assertEqual(absent["reason"], "hourly_observations_required")
        partial = detect_night_overuse(
            [*_day(date(2026, 1, 1), 1), *_day(date(2026, 1, 2), 1), *_day(start, 9, omit=2)],
            **kwargs,
        )
        self.assertEqual(partial["episodes"], ())
        self.assertIsNone(partial["days"][0].quantity)
        self.assertIn("incomplete_hourly_coverage", partial["days"][0].reasons)
