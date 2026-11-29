import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from backend.resources.file_export import write_charge_xlsx


class FileExportTest(unittest.TestCase):
    def test_xlsx_report_keeps_values_and_never_writes_formula(self):
        calculation = {
            "id": 5, "office_id": "=A1", "start": "2026-08-01",
            "end": "2026-09-01", "currency": "RUB",
            "resources": [{
                "resource": "electricity", "unit": "kWh", "quantity": "0.1",
                "variable_charge_rub": "0.72", "estimated": False,
                "issues": ["Оценка <по времени>"],
            }],
        }
        with TemporaryDirectory() as directory:
            path = Path(directory) / "report.xlsx"
            write_charge_xlsx(calculation, path)
            with ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
                root = ElementTree.fromstring(archive.read("xl/worksheets/report.xml"))
        data = root.findall("{*}sheetData/{*}row/{*}c")
        cells = {cell.get("r"): cell for cell in data}
        self.assertEqual(cells["B2"].findtext("{*}is/{*}t"), "=A1")
        self.assertEqual(cells["I2"].findtext("{*}is/{*}t"), "0.72")
        self.assertEqual(cells["K2"].findtext("{*}is/{*}t"), "Оценка <по времени>")
        self.assertEqual(cells["J2"].findtext("{*}v"), "0")
        self.assertIsNone(root.find(".//{*}f"))
