import base64
import unittest
from pathlib import Path

from backend.analytics.archive import DemoArchive
from demo.energy_web import WebDemo


ARCHIVE = Path(__file__).resolve().parents[2] / "dataset/pei-demo-2026q3-v1.zip"
MONTHLY = {"mode": "monthly", "office_id": "DEMO-OPS-0012", "start": "2026-08-01", "end": "2026-09-01",
           "reference_start": "2025-08-01", "reference_end": "2025-09-01"}


class WebImportTest(unittest.TestCase):
    def test_uploaded_rows_require_confirmation_and_keep_provenance(self):
        with DemoArchive(ARCHIVE) as archive:
            app = WebDemo(archive)
            try:
                example = app.preview(MONTHLY)
                data = app.sample(example["token"]) + "unknown,2026-08-02T00:00:00+03:00,5,kWh,\n"
                staged = app.preview({**MONTHLY, "file": {
                    "name": "readings.csv", "content_base64": base64.b64encode(data.encode()).decode(),
                }})
                token = staged["token"]
                self.assertEqual(staged["candidates"], 4)
                self.assertEqual(staged["issues"][0]["line"], 6)
                blocked = app.confirm({"token": token})
                self.assertIsNone(blocked["report"])
                self.assertEqual(blocked["receipt"]["applied"], 0)
                complete = app.confirm({"token": token, "partial": True})
                self.assertEqual(complete["receipt"]["applied"], 4)
                self.assertEqual(complete["report"]["source"]["data_origin"], "uploaded_unverified")
                self.assertEqual(str(complete["report"]["current"]["quantity"]), "520.126072")
                repeated = app.confirm({"token": token, "partial": True})
                self.assertTrue(repeated["receipt"]["replayed"])
                self.assertEqual(repeated["report"], complete["report"])
            finally:
                app.close()
