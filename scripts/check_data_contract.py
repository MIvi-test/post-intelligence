"""Check the proposed v2 field dictionary against the v1 header inventory."""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
META = {"type", "required", "nullable", "unit", "enum", "min", "max", "source", "derivation", "example", "current_mapping", "introduced_version"}
TYPES = {"string", "decimal", "date", "timestamp", "boolean", "integer", "json", "array"}


def load_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result
    with path.open(encoding="utf-8") as source:
        return json.load(source, object_pairs_hook=unique)


def check(archive, dictionary, mapping):
    errors = []
    fields = load_json(dictionary)
    inventory = load_json(mapping)
    if not isinstance(fields, dict) or not isinstance(inventory, dict):
        return ["dictionary and mapping must be JSON objects"]
    entities, tables = fields.get("entities"), inventory.get("tables")
    if not isinstance(entities, dict) or not isinstance(tables, dict):
        return ["entities and tables must be JSON objects"]
    if fields.get("schema_version") != inventory.get("target_version"):
        errors.append("dictionary schema_version differs from mapping target_version")
    if inventory.get("source_version") != "1" or inventory.get("target_version") != "2":
        errors.append("mapping must identify source version 1 and target version 2")
    import_schemas = fields.get("import_schemas")
    if not isinstance(import_schemas, dict) or set(import_schemas) != {"measures", "readings"}:
        errors.append("import_schemas must define measures and readings")
    else:
        for entity, columns in import_schemas.items():
            definition = entities.get(entity, {})
            known = definition.get("fields", {}) if isinstance(definition, dict) else {}
            if (not isinstance(columns, list) or not columns
                    or any(not isinstance(column, str) or column not in known for column in columns)
                    or len(columns) != len(set(columns))):
                errors.append(f"{entity}: import schema must contain unique known fields in order")
    headers = {}
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            if not info.filename.endswith('.csv'):
                continue
            table = Path(info.filename).stem
            if table in headers:
                errors.append(f"duplicate CSV table: {table}")
                continue
            with z.open(info) as raw:
                with io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
                    header = next(csv.reader(stream, strict=True), [])
            if not header or any(not h for h in header) or len(header) != len(set(header)):
                errors.append(f"{info.filename}: empty or duplicate header")
            headers[table] = set(header)
    for table in sorted(headers.keys() - tables.keys()):
        errors.append(f"{table}: CSV missing from mapping")
    for table in sorted(tables.keys() - headers.keys()):
        errors.append(f"{table}: mapping has no CSV")
    for table, columns in sorted(tables.items()):
        if not isinstance(columns, dict):
            errors.append(f"{table}: mapping table must be an object")
            continue
        for column in sorted(headers.get(table, set()) - columns.keys()):
            errors.append(f"{table}.{column}: CSV header missing from mapping")
        for column in sorted(columns.keys() - headers.get(table, set())):
            errors.append(f"{table}.{column}: mapping column missing from CSV")
        for column, entry in sorted(columns.items()):
            where = f"{table}.{column}"
            if not isinstance(entry, dict) or set(entry) != {"target", "action"} or not isinstance(entry.get("action"), str) or not entry["action"].strip():
                errors.append(f"{where}: expected target and nonempty action")
                continue
            target = entry['target']
            definition = entities.get(table)
            entity_fields = definition.get('fields', {}) if isinstance(definition, dict) else {}
            if not isinstance(entity_fields, dict):
                entity_fields = {}
            if target is not None and (not isinstance(target, str) or not target or target not in entity_fields):
                errors.append(f"{where}: target {target!r} missing in dictionary entity {table}")
            elif target is not None and isinstance(entity_fields[target], dict) and entity_fields[target].get('current_mapping') != f'{table}.csv:{column}':
                errors.append(f"{where}: target {target} does not point back to this column")
    for entity, definition in sorted(entities.items()):
        if not isinstance(definition, dict) or not isinstance(definition.get('fields'), dict):
            errors.append(f"{entity}: fields must be an object")
            continue
        for name, meta in sorted(definition['fields'].items()):
            where = f"{entity}.{name}"
            if not isinstance(meta, dict) or set(meta) != META:
                errors.append(f"{where}: invalid metadata keys")
                continue
            if not isinstance(meta['type'], str) or meta['type'] not in TYPES or meta['required'] not in ('required', 'conditional') or not isinstance(meta['nullable'], bool):
                errors.append(f"{where}: invalid type, required or nullable")
            if meta['introduced_version'] != fields.get('schema_version'):
                errors.append(f"{where}: introduced_version differs from schema_version")
            ref = meta['current_mapping']
            if ref is None:
                continue
            if not isinstance(ref, str) or ref.count(':') != 1 or not ref.split(':')[0].endswith('.csv'):
                errors.append(f"{where}: malformed current_mapping {ref!r}")
                continue
            csv_name, column = ref.split(':')
            table = csv_name[:-4]
            if column not in headers.get(table, set()):
                errors.append(f"{where}: current_mapping {ref} missing from CSV")
            table_mapping = tables.get(table, {})
            entry = table_mapping.get(column, {}) if isinstance(table_mapping, dict) else {}
            if table != entity or not isinstance(entry, dict) or entry.get('target') != name:
                errors.append(f"{where}: current_mapping {ref} does not point back to this field")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, default=ROOT / 'dataset/pei-demo-2026q3-v1.zip')
    parser.add_argument('--dictionary', type=Path, default=ROOT / 'dataset/schemas/fields.json')
    parser.add_argument('--mapping', type=Path, default=ROOT / 'dataset/schemas/v1-legacy-mapping.json')
    args = parser.parse_args()
    try:
        errors = check(args.archive, args.dictionary, args.mapping)
    except (OSError, ValueError, zipfile.BadZipFile, csv.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    for error in errors:
        print(f"ERROR: {error}")
    print(f"Contract check: {len(errors)} error(s)")
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
