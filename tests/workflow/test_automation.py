from contextlib import closing
from datetime import date
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from backend.analytics.archive import DemoArchive
from demo.energy_web import WebDemo


class AutomationTest(TestCase):
    def test_extended_episode_remains_the_same_execution_in_later_windows(self):
        archive_file = Path(__file__).resolve().parents[2] / "dataset/pei-demo-2026q3-v1.zip"
        office = "DEMO-OPS-0015"
        with DemoArchive(archive_file) as archive, closing(WebDemo(archive)) as app:
            def report(selection):
                start = date.fromisoformat(selection["start"])
                end = date.fromisoformat(selection["end"])
                return {"analysis": {"status": "available", "model_version": "test"},
                        "recommendations": [{"id": start.isoformat(), "office_id": office, "status": "potential",
                                             "period": {"start": start, "end_exclusive": end},
                                             "observation": {"excess": "1", "baseline": "1", "residual_cost_rub": None}}]}

            with patch.object(app, "daily_diagnosis", side_effect=report):
                rule = app.automation.save({
                    "office_id": office, "name": "Повтор эпизода", "resource": "water", "logic": "all",
                    "conditions": [{"metric": "days", "minimum": "1"}],
                })["rule"]
                version = {"id": rule["id"], "expected_version": 1, "expected_status": "draft"}
                app.automation.set_status({**version, "status": "active"})
                version["expected_status"] = "active"
                incident_id = "test-incident"
                app.incidents.db.execute(
                    """INSERT INTO energy_incident (id,office_id,signal_source,resource,period_start,period_end,title)
                       VALUES (%s,%s,'test','water','2026-08-03','2026-08-06','Тест')""",
                    (incident_id, office),
                )
                with patch.object(app.incidents, "record_recommendation", return_value={"id": incident_id}) as register:
                    statuses, proposals = [], []
                    for start, end in [("03", "06"), ("03", "13"), ("07", "13")]:
                        period = {**version, "start": "2026-08-" + start, "end": "2026-08-" + end}
                        plan = app.automation.preview(period)
                        proposals.append(plan["episodes"][0]["planned_action"]["status"])
                        self.assertEqual(register.call_count, int(bool(statuses)))
                        outcome, = app.automation.execute({**period, "token": plan["token"]})["outcomes"]
                        statuses.append(outcome["status"])
                    self.assertEqual(proposals, ["candidate", "duplicate", "duplicate"])
                    self.assertEqual(statuses, ["applied", "duplicate", "duplicate"])
                    register.assert_called_once()
