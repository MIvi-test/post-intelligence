"""Validate the documented structural subset of a PEI v2 release ZIP."""
import argparse
import csv
import hashlib
import io
import json
import re
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_FILES = 256
MAX_MANIFEST = 4 * 1024 * 1024
MAX_FILE = 4 * 1024**3
MAX_TOTAL = 16 * 1024**3
MAX_FIELD = 1024 * 1024
ARCHETYPES = {'rural_small': 360, 'settlement': 240, 'urban_medium': 480, 'urban_large': 120}


def fail(message):
    raise ValueError(message)


def require(condition, message):
    if not condition:
        fail(message)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'duplicate JSON key: {key}')
        result[key] = value
    return result


def validate(path):
    report = {'status': 'failed', 'checks': [], 'tables': {}, 'not_checked': [
        'complete schema and foreign keys', 'physical and financial invariants',
        'detector quality', 'runtime import and performance']}
    csv.field_size_limit(MAX_FIELD)
    with ZipFile(path) as archive:
        infos = archive.infolist()
        require(len(infos) <= MAX_FILES, 'too many ZIP entries')
        names = [i.filename for i in infos]
        require(len(names) == len(set(names)), 'duplicate ZIP entry')
        require(all(not i.is_dir() and not i.filename.startswith('/') and
                    '\\' not in i.filename and all(p not in ('', '.', '..') for p in i.filename.split('/'))
                    and str(PurePosixPath(i.filename)) == i.filename for i in infos), 'unsafe ZIP path')
        require(all(i.file_size <= MAX_FILE and not (i.flag_bits & 1) for i in infos), 'file too large or encrypted')
        require(sum(i.file_size for i in infos) <= MAX_TOTAL, 'archive exceeds uncompressed size limit')
        require('manifest.json' in names and archive.getinfo('manifest.json').file_size <= MAX_MANIFEST, 'missing or oversized manifest')
        manifest = json.loads(archive.read('manifest.json').decode('utf-8'), object_pairs_hook=unique_object)
        require(isinstance(manifest, dict), 'manifest must be an object')
        require(manifest.get('dataset_id') in {'pei-demo-2026q3-v2', 'pei-demo-2026q3-v2-cold-wave', 'pei-demo-2026q3-v2-overruns'}, 'unexpected dataset_id')
        require(type(manifest.get('dataset_schema_version')) is int and manifest['dataset_schema_version'] == 2, 'expected dataset_schema_version=2')
        require(manifest.get('synthetic') is True, 'synthetic must be true')
        require(manifest.get('start_date') == '2023-10-01' and manifest.get('end_date_exclusive') == '2026-10-01' and manifest.get('as_of') == '2026-09-30', 'unexpected release period or as_of')
        require((date.fromisoformat(manifest['end_date_exclusive']) - date.fromisoformat(manifest['start_date'])).days == 1096, 'invalid release length')
        for key in ('generator_version',):
            require(isinstance(manifest.get(key), str) and bool(manifest[key].strip()), f'missing {key}')
        for key in ('assumptions', 'reference_versions', 'scenarios'):
            require(isinstance(manifest.get(key), (dict, list)) and bool(manifest[key]), f'missing {key}')
        created = manifest.get('created_at')
        require(isinstance(created, str), 'missing created_at')
        parsed = datetime.fromisoformat(created.replace('Z', '+00:00'))
        require(parsed.tzinfo is not None and parsed.utcoffset() is not None, 'created_at requires offset')
        files = manifest.get('files')
        require(isinstance(files, dict) and bool(files), 'files must be a nonempty object')
        require(set(names) == {'manifest.json', *files}, 'ZIP entries differ from manifest')
        require('offices.csv' in files and 'regions.csv' in files, 'offices.csv and regions.csv required')
        report['dataset_id'] = manifest['dataset_id']
        region_ids = set()
        offices = []
        for name, metadata in files.items():
            require(isinstance(name, str) and isinstance(metadata, dict), 'invalid file metadata')
            digest = metadata.get('sha256')
            require(isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{64}', digest), f'{name}: invalid sha256')
            for field in ('schema', 'source'):
                require(isinstance(metadata.get(field), str) and bool(metadata[field].strip()), f'{name}: missing {field}')
            hasher = hashlib.sha256()
            with archive.open(name) as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    hasher.update(block)
            require(hasher.hexdigest() == digest, f'{name}: SHA-256 mismatch')
            if not name.endswith('.csv'):
                continue
            expected = metadata.get('rows')
            require(type(expected) is int and expected >= 0, f'{name}: invalid rows')
            with io.TextIOWrapper(archive.open(name), encoding='utf-8-sig', newline='') as stream:
                reader = csv.DictReader(stream, strict=True)
                headers = reader.fieldnames
                require(headers and all(headers) and len(headers) == len(set(headers)), f'{name}: invalid header')
                needed = {'id'} if name == 'regions.csv' else {'id', 'region_id', 'type', 'timezone'} if name == 'offices.csv' else set()
                require(needed.issubset(headers), f'{name}: missing required columns {sorted(needed - set(headers))}')
                count = 0
                for row in reader:
                    count += 1
                    require(None not in row and None not in row.values(), f'{name}: invalid column count at line {reader.line_num}')
                    if name == 'regions.csv':
                        require(count <= 20 and row['id'] and row['id'] not in region_ids, 'invalid or duplicate region id')
                        region_ids.add(row['id'])
                    elif name == 'offices.csv':
                        require(count <= 1200, 'too many offices')
                        offices.append((row['id'], row['region_id'], row['type'], row['timezone']))
                require(count == expected, f'{name}: row count mismatch (expected {expected}, found {count})')
                report['tables'][name] = {'rows': count, 'sha256': digest}
        require(len(region_ids) == 20 and len(offices) == 1200, 'expected 20 regions and 1200 offices')
        ids = [row[0] for row in offices]
        require(all(ids) and len(set(ids)) == 1200, 'invalid or duplicate office id')
        counts = Counter(row[1] for row in offices)
        require(set(counts) == region_ids and all(30 <= n <= 120 for n in counts.values()), 'invalid region references or office quotas')
        require(len(set(counts.values())) > 1, 'region distribution must not be uniform')
        require(Counter(row[2] for row in offices) == ARCHETYPES, 'invalid archetype quotas')
        zones = {row[3] for row in offices}
        for zone in zones:
            require(bool(zone), 'empty timezone')
            try:
                ZoneInfo(zone)
            except (ZoneInfoNotFoundError, ValueError):
                fail(f'invalid IANA timezone: {zone}')
        offsets = {datetime(2026, 9, 30, 12, tzinfo=ZoneInfo(zone)).utcoffset() for zone in zones}
        require(len(offsets) >= 5, 'fewer than five UTC offsets at as_of')
        quotas = manifest.get('region_quotas')
        require(isinstance(quotas, dict) and quotas == dict(counts), 'region_quotas must match offices')
        report['distribution'] = {'regions': dict(sorted(counts.items())), 'archetypes': dict(ARCHETYPES), 'timezones': sorted(zones)}
        report['checks'] = ['ZIP structure and bounded uncompressed sizes', 'manifest metadata', 'file SHA-256', 'CSV row counts and syntax', 'office and region quotas and references', 'archetypes and IANA timezones']
        report['status'] = 'passed'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive')
    args = parser.parse_args()
    try:
        report = validate(args.archive)
    except (ValueError, KeyError, TypeError, OSError, UnicodeError, csv.Error, BadZipFile, RuntimeError, OverflowError) as exc:
        report = {'status': 'failed', 'error': str(exc), 'not_checked': ['remaining checks after first failure']}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
