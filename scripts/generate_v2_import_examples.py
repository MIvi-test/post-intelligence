#!/usr/bin/env python3
"""Generate canonical v2 import templates and archive-backed examples (CSV/XLSX)."""
import argparse
import csv
import io
import json
from pathlib import Path
import zipfile
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
METER = 'V2-OPS-0010/electricity/meter'
OFFICE = 'V2-OPS-0010'
DATES = {'2025-08-01', '2025-09-01', '2026-08-01', '2026-09-01'}


def archive_rows(archive, name):
    with archive.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding='utf-8-sig', newline=''))


def build(archive_path, dictionary):
    schema = json.loads(dictionary.read_text(encoding='utf-8'))
    columns = schema['import_schemas']
    for entity in ('measures', 'readings'):
        fields = columns[entity]
        if not fields or len(fields) != len(set(fields)) or any(f not in schema['entities'][entity]['fields'] for f in fields):
            raise ValueError(f'{entity}: invalid import schema')
    with zipfile.ZipFile(archive_path) as archive:
        offices = [x for x in archive_rows(archive, 'offices.csv') if x['id'] == OFFICE and x['code'] == OFFICE]
        meters = [x for x in archive_rows(archive, 'meters.csv') if x['id'] == METER and x['office_id'] == OFFICE and x['unit'] == 'kWh']
        measures = [x for x in archive_rows(archive, 'portfolio_catalog.csv') if x['id'] == OFFICE + '/lighting' and x['office_id'] == OFFICE]
        readings = [x for x in archive_rows(archive, 'readings.csv') if x['meter_id'] == METER and x['local_date'] in DATES]
    if len(offices) != 1 or len(meters) != 1 or len(measures) != 1 or len(readings) != 4 or {x['local_date'] for x in readings} != DATES:
        raise ValueError('archive example or linked IDs missing or duplicated')
    measures[0]["office_id"] = offices[0]["code"]
    aliases = schema.get("import_wire_aliases", {})
    examples = {"measures": measures, "readings": sorted(readings, key=lambda x: x["measured_at"])}
    wire_headers, wire_rows = {}, {}
    for entity, header in columns.items():
        names = aliases.get(entity, {})
        wire_headers[entity] = [names.get(field, field) for field in header]
        wire_rows[entity] = [{names.get(field, field): row[field] for field in header}
                             for row in examples[entity]]
    return wire_headers, wire_rows



def csv_bytes(rows):
    out = io.StringIO(newline='')
    csv.writer(out, lineterminator='\n').writerows(rows)
    return out.getvalue().encode('utf-8')


def xlsx_bytes(rows):
    # Inline strings keep identifiers, dates and decimal precision intact.
    def cell(col, row, value):
        return f'<c r="{chr(65 + col)}{row}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'
    sheet = ''.join(f'<row r="{n}">' + ''.join(cell(i, n, v) for i, v in enumerate(row)) + '</row>' for n, row in enumerate(rows, 1))
    files = {
        '[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
        '_rels/.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml': '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Import" sheetId="1" r:id="rId1"/></sheets></workbook>',
        'xl/_rels/workbook.xml.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        'xl/worksheets/sheet1.xml': '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + sheet + '</sheetData></worksheet>',
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for name, value in files.items():
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, value.encode('utf-8'))
    return out.getvalue()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive', type=Path, default=ROOT / 'dataset/pei-demo-2026q3-v2.zip')
    p.add_argument('--dictionary', type=Path, default=ROOT / 'dataset/schemas/fields.json')
    p.add_argument('--output', type=Path, default=ROOT / 'examples/import')
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    columns, examples = build(args.archive, args.dictionary)
    args.output.mkdir(parents=True, exist_ok=True)
    mismatches = []
    for entity, header in columns.items():
        for kind, data in [('template', []), ('example', examples[entity])]:
            rows = [header] + [[row[field] for field in header] for row in data]
            for ext, content in [('csv', csv_bytes(rows)), ('xlsx', xlsx_bytes(rows))]:
                path = args.output / f'{entity}.v2.{kind}.{ext}'
                if args.check:
                    if not path.exists() or path.read_bytes() != content: mismatches.append(str(path))
                else:
                    path.write_bytes(content)
    if mismatches:
        raise SystemExit('Out of date: ' + ', '.join(mismatches))


if __name__ == '__main__':
    main()
