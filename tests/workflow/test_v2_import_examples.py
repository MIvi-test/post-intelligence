"""Check generated v2 examples against the ordinary import parsers."""
import base64
import csv
import json
from pathlib import Path
import unittest

from demo.portfolio_import import preview, read_file
from backend.resources.file_import import normalize_readings_file
from tests.workflow.test_portfolio_import import Connection

ROOT = Path(__file__).resolve().parents[2]


class ExamplesTest(unittest.TestCase):
    def test_examples_and_templates_match_dictionary_and_formats(self):
        contract = json.loads((ROOT / 'dataset/schemas/fields.json').read_text())
        schemas = contract['import_schemas']
        for entity, columns in schemas.items():
            aliases = contract.get("import_wire_aliases", {}).get(entity, {})
            columns = [aliases.get(column, column) for column in columns]
            for kind in ('template', 'example'):
                rows_by_format = []
                for ext in ('csv', 'xlsx'):
                    path = ROOT / f'examples/import/{entity}.v2.{kind}.{ext}'
                    upload = {'name': path.name, 'content_base64': base64.b64encode(path.read_bytes()).decode()}
                    headers, rows = read_file(upload)
                    self.assertEqual(headers, columns)
                    rows_by_format.append([row for _, row in rows])
                self.assertEqual(*rows_by_format)
                self.assertEqual(len(rows_by_format[0]), 0 if kind == 'template' else (1 if entity == 'measures' else 4))

    def test_examples_work_through_import_preview_and_reading_normalizer(self):
        mapping = {name: name for name in ('title', 'resource', 'capex_rub', 'annual_gross_savings_rub', 'annual_incremental_opex_rub', 'external_id', 'office_code', 'overlap_key', 'mandatory')}
        for ext in ('csv', 'xlsx'):
            path = ROOT / f'examples/import/measures.v2.example.{ext}'
            payload = {'file': {'name': path.name, 'content_base64': base64.b64encode(path.read_bytes()).decode()}, 'mapping': mapping, 'source_id': 'synthetic_v2_generator'}
            result = preview(Connection(), 'user', [{'id': 'V2-OPS-0010', 'code': 'V2-OPS-0010', 'resources': ['electricity']}], payload)
            self.assertTrue(result['ready'], result)
            self.assertEqual(result['rows'][0]['state'], 'new')
            normalized = normalize_readings_file(ROOT / f'examples/import/readings.v2.example.{ext}')
            rows = list(csv.DictReader(normalized))
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(not row['format_error'] for row in rows))

    def test_archive_example_values(self):
        with (ROOT / 'examples/import/readings.v2.example.csv').open(encoding='utf-8', newline='') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[-2]['value'], '50413.913720')
        self.assertEqual(rows[-1]['value'], '51932.292621')
        self.assertTrue(all(x['meter_id'] == 'V2-OPS-0010/electricity/meter' for x in rows))


if __name__ == '__main__':
    unittest.main()
