import csv
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from backend.resources.accounting import Meter, Reading
from backend.resources.file_import import normalize_readings_file
from backend.resources.interval_import import preview_mixed_csv


NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"


class FileImportTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def test_csv_mapping_date_decimal_and_source_line(self):
        path = self.directory / "readings.csv"
        path.write_text(
            "\nОПС;Прибор;Дата;Количество;Ед.\n"
            "12;M1;31.08.2026 12:00;10,25;kWh\n\n"
            "13;M1;31.08.2026 12:00;11,75;kWh\n"
            "12;M1;31.08.2026 12:00;12.40;kWh\n",
            encoding="utf-8-sig",
        )
        reader = csv.DictReader(normalize_readings_file(
            path,
            columns={"meter_id": "Прибор", "measured_at": "Дата", "value": "Количество",
                     "unit": "Ед.", "office_code": "ОПС"},
            delimiter=";",
            decimal_separator=",",
            date_format="%d.%m.%Y %H:%M",
            timezone_name="Europe/Moscow",
            office_code="12",
        ))
        self.assertEqual(next(reader), {
            "meter_id": "M1", "measured_at": "2026-08-31T09:00:00+00:00",
            "value": "10.25", "unit": "kWh", "interval_start": "", "format_error": "",
            "raw_measured_at": "31.08.2026 12:00", "raw_value": "10,25", "raw_unit": "kWh", "raw_interval_start": "",
        })
        self.assertEqual(reader.line_num, 3)
        self.assertIn("office code", next(reader)["format_error"])
        self.assertEqual(reader.line_num, 5)
        self.assertIn("decimal separator", next(reader)["format_error"])

    def _workbook(self, sheet_xml: str) -> Path:
        path = self.directory / "book.xlsx"
        with ZipFile(path, "w") as archive:
            archive.writestr("xl/workbook.xml", f"""
                <workbook xmlns="{NS}" xmlns:r="{REL}">
                  <workbookPr date1904="1"/>
                  <sheets>
                    <sheet name="Notes" sheetId="1" r:id="notes"/>
                    <sheet name="Readings" sheetId="2" r:id="readings"/>
                  </sheets>
                </workbook>
            """)
            archive.writestr("xl/_rels/workbook.xml.rels", f"""
                <Relationships xmlns="{PACKAGE}">
                  <Relationship Id="notes" Type="{REL}/worksheet" Target="worksheets/notes.xml"/>
                  <Relationship Id="readings" Type="{REL}/worksheet" Target="worksheets/input.xml"/>
                  <Relationship Id="shared" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/>
                </Relationships>
            """)
            archive.writestr("xl/worksheets/notes.xml", f'<worksheet xmlns="{NS}"><sheetData/></worksheet>')
            archive.writestr("xl/worksheets/input.xml", sheet_xml)
            archive.writestr("xl/sharedStrings.xml", f"""
                <sst xmlns="{NS}"><si><r><t>M</t></r><r><t>1</t></r></si></sst>
            """)
        return path

    def test_xlsx_named_sheet_values_and_formula_error(self):
        path = self._workbook(f"""
            <worksheet xmlns="{NS}">
              <sheetData>
                <row r="1">
                  <c r="A1" t="inlineStr"><is><t>meter_id</t></is></c>
                  <c r="B1" t="inlineStr"><is><t>measured_at</t></is></c>
                  <c r="D1" t="inlineStr"><is><t>value</t></is></c>
                  <c r="E1" t="inlineStr"><is><t>unit</t></is></c>
                </row>
                <row r="3">
                  <c r="A3" t="s"><v>0</v></c>
                  <c r="B3"><v>1.5</v></c>
                  <c r="D3"><v>12.5</v></c>
                  <c r="E3" t="inlineStr"><is><t>kWh</t></is></c>
                </row>
                <row r="4">
                  <c r="A4" t="s"><v>0</v></c>
                  <c r="B4" t="d"><v>1904-01-03T00:00:00Z</v></c>
                  <c r="D4"><f>SUM(10,5)</f><v>15</v></c>
                  <c r="E4" t="inlineStr"><is><t>kWh</t></is></c>
                </row>
              </sheetData>
            </worksheet>
        """)
        reader = csv.DictReader(normalize_readings_file(
            path, sheet="Readings", timezone_name="UTC", decimal_separator=",",
        ))
        self.assertEqual(next(reader), {
            "meter_id": "M1", "measured_at": "1904-01-02T12:00:00+00:00",
            "value": "12.5", "unit": "kWh", "interval_start": "", "format_error": "",
            "raw_measured_at": "1.5", "raw_value": "12.5", "raw_unit": "kWh", "raw_interval_start": "",
        })
        self.assertEqual(reader.line_num, 3)
        self.assertIn("formula cells", next(reader)["format_error"])

    def test_xlsx_rejects_dtd(self):
        path = self._workbook(f'<!DOCTYPE worksheet><worksheet xmlns="{NS}"/>')
        with self.assertRaisesRegex(ValueError, "document types"):
            normalize_readings_file(path, sheet="Readings")

    def test_mixed_import_reports_overlap_and_duplicate_without_losing_line_numbers(self):
        path = self.directory / "mixed.csv"
        path.write_text(
            "meter_id,measured_at,value,unit,from\n"
            "C,2026-08-02T00:00Z,20,kWh,\n"
            "I,2026-08-02T00:00Z,5,kWh,2026-08-01T00:00Z\n"
            "I,2026-08-03T00:00Z,3,kWh,2026-08-01T00:00Z\n"
            "I,2026-08-03T00:00Z,8,kWh,2026-08-02T00:00Z\n"
            "I,2026-08-03T12:00Z,2,kWh,2026-08-02T12:00Z\n"
            "\n"
            "I,2026-08-04T12:00Z,4,kWh,2026-08-03T12:00Z\n",
            encoding="utf-8",
        )
        instant = datetime(2026, 8, 1, tzinfo=timezone.utc)
        end = instant.replace(day=2)
        with normalize_readings_file(path, columns={"interval_start": "from"}) as source:
            readings, issues = preview_mixed_csv(
                source,
                {"C": Meter("C", "office", "electricity", "kWh", instant)},
                {"I": Meter("I", "office", "electricity", "kWh", instant)},
                [
                    (Reading("C", instant, Decimal(1), "kWh"), None),
                    (Reading("I", end, Decimal(5), "kWh"), instant),
                ],
                max_increase=Decimal(10),
            )
        self.assertEqual(
            [(reading.meter_id, reading.value, start) for reading, start in readings],
            [("C", Decimal(20), None), ("I", Decimal(4), instant.replace(day=3, hour=12))],
        )
        self.assertEqual(
            [(issue.line, issue.severity) for issue in issues],
            [(2, "warning"), (3, "warning"), (4, "error"), (5, "error"), (6, "error")],
        )
