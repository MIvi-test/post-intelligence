from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import Mock

from backend.analytics.anomalies import AnomalyPolicy, analyze_anomalies
from backend.analytics.model import Observation


JANUARY = date(2026, 1, 1)
DAY = timedelta(days=1)


def sample(day, hdd, *, increase=0, quality="modeled", rate=D(3)):
    return Observation(
        "A", day, "heat", "Gcal", D(1 + hdd + increase), None, quality, "tariff",
        D(8), 20, D(hdd), D(0), rate,
    )


class AnomalyTests(TestCase):
    def test_cold_load_is_explained_by_weather_and_training_precedes_scoring(self):
        training = [sample(JANUARY + index * DAY, index % 13) for index in range(60)]
        start = JANUARY + 60 * DAY
        current = [sample(start + index * DAY, 23) for index in range(3)]
        result = analyze_anomalies(training + current, start, start + 3 * DAY)
        self.assertEqual(result["episodes"], [])
        self.assertLess(result["training"]["end"], start)
        self.assertLessEqual(result["training"]["end"], result["validation"]["start"])
        self.assertEqual(result["validation"]["end"], start)
        self.assertAlmostEqual(result["days"][0]["expected"], D(24), places=4)
        self.assertIsNotNone(result["validation"]["mae"])

    def test_sustained_excess_is_one_episode_and_missing_data_splits_the_series(self):
        training = [sample(JANUARY + index * DAY, 5) for index in range(35)]
        start = JANUARY + 35 * DAY
        current = [sample(start + index * DAY, 5, increase=4) for index in (0, 1, 2, 4, 5)]
        current.append(sample(start + 6 * DAY, 5, increase=100, quality="invalid"))
        end = start + 7 * DAY
        result = analyze_anomalies(training + current, start, end)
        episode, = result["episodes"]
        self.assertEqual((episode["start"], episode["end"], episode["active"]), (start, start + 3 * DAY, False))
        self.assertEqual(episode["observed"], D(30))
        self.assertEqual(episode["expected"], D(18))
        self.assertEqual(episode["estimated_cost_rub"], D(36))
        self.assertEqual([issue["code"] for issue in result["warnings"]],
                         ["missing_day", "invalid_or_untrusted_observation"])

    def test_tariff_must_apply_and_low_confidence_median_is_only_informational(self):
        start = JANUARY + 35 * DAY
        history = [sample(JANUARY + index * DAY, 5) for index in range(35)]
        current = [replace(sample(start + index * DAY, 5, increase=4), tariff_id=None)
                   for index in range(3)]
        result = analyze_anomalies(history + current, start, start + 3 * DAY)
        self.assertIsNone(result["episodes"][0]["estimated_cost_rub"])
        self.assertTrue(result["episodes"][0]["active"])

        missing_tariff = AnomalyPolicy(absolute_threshold=None, cost_threshold=D(10))
        self.assertEqual(analyze_anomalies(history + current, start, start + 3 * DAY,
                                           policy=missing_tariff)["episodes"], [])

        sparse_history = [replace(history[index], hdd=None) for index in range(0, 35, 7)]
        result = analyze_anomalies(sparse_history + current, start, start + DAY)
        self.assertEqual(result["days"][0]["confidence"], "low")
        self.assertEqual(result["days"][0]["expected"], D(6))
        self.assertEqual(result["episodes"], [])
    def test_warm_day_diagnostic_is_descriptive_and_excludes_unusable_days(self):
        history = [replace(sample(JANUARY + index * DAY, 0), resource="electricity", unit="kWh",
                           temperature_c=D(24)) for index in range(35)]
        start = JANUARY + 35 * DAY
        current = [replace(history[0], day=start, quantity=D(2)),
                   replace(history[0], day=start + DAY, quantity=D(20), quality="invalid"),
                   replace(history[0], day=start + 2 * DAY, temperature_c=D(10))]
        result = analyze_anomalies(history + current, start, start + 3 * DAY)
        diagnostic = result["warm_open_day_diagnostic"]
        self.assertEqual(diagnostic["count"], 1)
        self.assertEqual(diagnostic["observed"], D(2))
        self.assertEqual(diagnostic["interpretation"], "descriptive_only_not_an_alert_or_cause")
        self.assertEqual(result["episodes"], [])

    def test_nonfinite_temperature_is_not_a_warm_day(self):
        history = [replace(sample(JANUARY + index * DAY, 0), resource="electricity", unit="kWh",
                           temperature_c=None) for index in range(35)]
        start = JANUARY + 35 * DAY
        current = [replace(history[0], day=start + i * DAY, temperature_c=value)
                   for i, value in enumerate((D("NaN"), D("Infinity"), D(24)))]
        result = analyze_anomalies(history + current, start, start + 3 * DAY)
        self.assertEqual(result["warm_open_day_diagnostic"]["count"], 1)

    def test_web_diagnosis_preserves_descriptive_evidence(self):
        from demo.energy_web import WebDemo

        start = JANUARY + 35 * DAY
        history = [replace(sample(JANUARY + index * DAY, 0), resource="electricity", unit="kWh",
                           temperature_c=D(24)) for index in range(35)]
        current = [replace(history[0], day=start, quantity=D(2))]
        office = Mock()
        archive = Mock(start=JANUARY, end=start + DAY, offices={"A": office},
                       manifest={"dataset_id": "synthetic"})
        archive.applicable.return_value = {"A"}
        archive.daily.return_value = history + current
        archive.known_incident_dates.return_value = {}
        archive.has_table.return_value = False
        app = Mock(archive=archive)
        app.registry.get.return_value = {"id": "A", "status": "active", "dataset_id": "synthetic"}
        app._work_range.return_value = (start, start + DAY)
        result = WebDemo.daily_diagnosis(app, {"office_id": "A", "resource": "electricity"})
        self.assertEqual(result["analysis"]["warm_open_day_diagnostic"]["count"], 1)
        self.assertEqual(result["analysis"]["warm_open_day_diagnostic"]["interpretation"],
                         "descriptive_only_not_an_alert_or_cause")
        self.assertEqual(result["analysis"]["episodes"][0]["evidence"], ["spike"])


class ResourceAnomalyTests(TestCase):
    def test_spike_drift_and_chronic_use_disjoint_days(self):
        from backend.analytics.anomalies import resource_anomaly_policy

        start = JANUARY + 40 * DAY
        history = [sample(JANUARY + index * DAY, 9) for index in range(40)]
        current = [sample(start + index * DAY, 9, increase=increase)
                   for index, increase in enumerate([8, 0, *([1] * 10), 0, *([0] * 22)])]
        peers = {row.day: D(7) for row in current[13:]}
        result = analyze_anomalies(history + current, start, current[-1].day + DAY,
                                   policy=resource_anomaly_policy("heat"), peer_expectations=peers)
        losses = result["loss_categories"]
        self.assertEqual([losses[k][0]["count"] for k in ("detected", "potential", "chronic")], [1, 10, 22])
        self.assertEqual([losses[k][0]["estimated_cost_rub"] for k in ("detected", "potential", "chronic")],
                         [D(24), D(30), D(198)])

    def test_known_faults_are_excluded_from_fit_and_holdout(self):
        from backend.analytics.anomalies import resource_anomaly_policy

        start = JANUARY + 40 * DAY
        exclusions = {JANUARY + index * DAY for index in (0, 38, 39)}
        history = [sample(JANUARY + index * DAY, 9,
                          increase=100 if JANUARY + index * DAY in exclusions else 0)
                   for index in range(40)]
        result = analyze_anomalies(history + [sample(start, 9)], start, start + DAY,
                                   policy=resource_anomaly_policy("heat"), excluded_training_dates=exclusions)
        self.assertEqual(result["training"]["available_count"], 37)
        self.assertEqual(result["validation"]["mae"], 0)
        self.assertEqual(result["days"][0]["expected"], 10)

    def test_chronic_loss_has_peer_baseline_even_without_history(self):
        from backend.analytics.anomalies import analyze_anomalies, resource_anomaly_policy

        current = [sample(JANUARY + index * DAY, 9) for index in range(21)]
        result = analyze_anomalies(current, JANUARY, JANUARY + 21 * DAY,
                                   policy=resource_anomaly_policy("heat"),
                                   peer_expectations={row.day: D(7) for row in current})
        self.assertEqual(result["training"]["count"], 0)
        chronic, = result["loss_categories"]["chronic"]
        self.assertEqual(chronic["estimated_cost_rub"], D(189))

    def test_spike_is_detected_after_a_recent_unlabelled_episode(self):
        from backend.analytics.anomalies import resource_anomaly_policy

        start = JANUARY + 40 * DAY
        history = [sample(JANUARY + index * DAY, 9, increase=10 if index in (37, 38) else 0)
                   for index in range(40)]
        result = analyze_anomalies(history + [sample(start, 9, increase=8)], start, start + DAY,
                                   policy=resource_anomaly_policy("heat"))
        self.assertEqual(result["validation"]["upper_residual_p90"], D(10))
        self.assertEqual(result["episodes"][0]["evidence"], ["spike"])

    def test_water_sustained_small_leak_is_potential_loss(self):
        from backend.analytics.anomalies import resource_anomaly_policy

        start = JANUARY + 40 * DAY
        template = replace(sample(JANUARY, 0), resource="water", unit="m3", quantity=D("0.60"))
        history = [replace(template, day=JANUARY + index * DAY) for index in range(40)]
        current = [replace(template, day=start + index * DAY, quantity=D("0.63")) for index in range(10)]
        policy = resource_anomaly_policy("water")
        report = analyze_anomalies(history + current, start, start + 10 * DAY, policy=policy)
        self.assertEqual(report["episodes"], [])
        episode, = report["loss_categories"]["potential"]
        self.assertEqual(episode["count"], 10)
        self.assertEqual(episode["estimated_cost_rub"], D("0.90"))

        control = [replace(row, quantity=D("0.61")) for row in current]
        result = analyze_anomalies(history + control, start, start + 10 * DAY, policy=policy)
        self.assertEqual(result["loss_categories"]["potential"], [])

    def test_water_short_spike_clears_validated_baseline(self):
        from backend.analytics.anomalies import resource_anomaly_policy

        start = JANUARY + 40 * DAY
        template = replace(sample(JANUARY, 0), resource="water", unit="m3", quantity=D("0.60"))
        history = [replace(template, day=JANUARY + index * DAY) for index in range(40)]
        current = replace(template, day=start, quantity=D("0.80"))
        report = analyze_anomalies(history + [current], start, start + DAY, policy=resource_anomaly_policy("water"))
        episode, = report["episodes"]
        self.assertEqual(episode["evidence"], ["spike"])
        self.assertEqual(episode["estimated_cost_rub"], D("0.60"))
