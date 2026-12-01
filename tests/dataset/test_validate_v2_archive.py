import csv
import hashlib
import io
import json
from zipfile import ZipFile

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.validate_v2_archive import validate


def make_archive(path, mutate=None):
    regions = [{'id': f'R{i:02}'} for i in range(20)]
    quotas = {r['id']: 60 for r in regions}
    quotas['R00'], quotas['R01'] = 59, 61
    types = iter(['rural_small'] * 360 + ['settlement'] * 240 + ['urban_medium'] * 480 + ['urban_large'] * 120)
    zones = ['Europe/Moscow', 'Europe/Samara', 'Asia/Yekaterinburg', 'Asia/Omsk', 'Asia/Krasnoyarsk']
    offices = [{'id': f'O{n}', 'region_id': region, 'type': next(types), 'timezone': zones[n % 5]}
               for n, region in enumerate(r for r, count in quotas.items() for _ in range(count))]
    def table(rows):
        output = io.StringIO(newline='')
        writer = csv.DictWriter(output, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
        return output.getvalue().encode()
    contents = {'regions.csv': table(regions), 'offices.csv': table(offices)}
    manifest = {'dataset_id': 'pei-demo-2026q3-v2', 'dataset_schema_version': 2, 'synthetic': True,
                'start_date': '2023-10-01', 'end_date_exclusive': '2026-10-01', 'as_of': '2026-09-30',
                'created_at': '2026-10-01T00:00:00Z', 'generator_version': 'test',
                'assumptions': ['test'], 'reference_versions': {'test': '1'}, 'scenarios': ['test'],
                'region_quotas': quotas,
                'files': {name: {'sha256': hashlib.sha256(data).hexdigest(), 'rows': len(regions) if name == 'regions.csv' else len(offices), 'schema': 'test', 'source': 'test'} for name, data in contents.items()}}
    if mutate:
        mutate(manifest, contents)
    with ZipFile(path, 'w') as archive:
        archive.writestr('manifest.json', json.dumps(manifest))
        for name, data in contents.items():
            archive.writestr(name, data)


class ValidateV2ArchiveTests(TestCase):
    def test_valid_structural_subset(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "data.zip"
            make_archive(path)
            result = validate(path)
        self.assertEqual(result["status"], "passed")
        self.assertIn("physical and financial invariants", result["not_checked"])

    def test_rejects_bad_archive(self):
        cases = [
            (lambda m, c: m["files"]["offices.csv"].update(sha256="0" * 64), "SHA-256 mismatch"),
            (lambda m, c: m["files"]["offices.csv"].update(rows=1199), "row count mismatch"),
            (lambda m, c: m["region_quotas"].update(R00=60), "region_quotas"),
            (lambda m, c: m.update(synthetic=False), "synthetic"),
            (lambda m, c: c.update({"../unsafe.csv": b"x"}), "unsafe ZIP path"),
        ]
        for mutate, error in cases:
            with self.subTest(error=error), TemporaryDirectory() as directory:
                path = Path(directory) / "data.zip"
                make_archive(path, mutate)
                with self.assertRaisesRegex(ValueError, error):
                    validate(path)
