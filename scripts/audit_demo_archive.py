"""Verify the checked-in demo archive and emit its data dictionary as JSON."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from io import TextIOWrapper
from pathlib import Path
from zipfile import ZipFile


REFERENCES = {
    "offices.csv": {"region_id": "regions.csv", "group_id": "office_groups.csv"},
    "assets.csv": {"office_id": "offices.csv", "zone_id": "zones.csv"},
    "meters.csv": {"office_id": "offices.csv", "parent_id": "meters.csv"},
    "readings.csv": {"meter_id": "meters.csv"},
    "office_day.csv": {"office_id": "offices.csv"},
    "consumption_intervals.csv": {"office_id": "offices.csv", "meter_id": "meters.csv"},
    "charges.csv": {"office_id": "offices.csv", "tariff_id": "tariffs.csv"},
    "work_orders.csv": {"office_id": "offices.csv", "asset_id": "assets.csv", "incident_id": "incidents.csv"},
}


def rows(archive, name):
    with TextIOWrapper(archive.open(name), encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        headers = reader.fieldnames or []
        if not headers or any(not field for field in headers) or len(headers) != len(set(headers)):
            raise ValueError(f"{name}: missing or duplicate header")
        for record in reader:
            if None in record or None in record.values():
                raise ValueError(f"{name}: invalid column count at line {reader.line_num}")
            yield record


def audit(path):
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        files = manifest["files"]
        names = archive.namelist()
        if len(names) != len(set(names)) or set(names) != {"manifest.json", *files}:
            raise ValueError("Archive file set differs from the manifest")
        targets = {target for joins in REFERENCES.values() for target in joins.values()}
        keys = {target: {row["id"] for row in rows(archive, target)} for target in targets}
        tables = {}
        for name, metadata in files.items():
            with archive.open(name) as stream:
                digest = hashlib.sha256()
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != metadata["sha256"]:
                raise ValueError(f"{name}: invalid SHA-256")
            if not name.endswith(".csv"):
                continue
            with TextIOWrapper(archive.open(name), encoding="utf-8-sig", newline="") as handle:
                columns = next(csv.reader(handle, strict=True), [])
            missing, id_count, broken = Counter(), set(), Counter()
            count = 0
            for record in rows(archive, name):
                count += 1
                if not record.get("id") or record["id"] in id_count:
                    raise ValueError(f"{name}: missing or repeated ID at row {count + 1}")
                id_count.add(record["id"])
                missing.update(key for key, value in record.items() if not value)
                for field, target in REFERENCES.get(name, {}).items():
                    if record.get(field) and record[field] not in keys[target]:
                        broken[field] += 1
            if count != metadata["rows"]:
                raise ValueError(f"{name}: expected {metadata['rows']} rows, found {count}")
            tables[name] = {"rows": count, "columns": columns, "empty_cells": dict(missing),
                            "unresolved_references": dict(broken)}
        return {"dataset_id": manifest["dataset_id"], "schema_version": manifest["dataset_schema_version"], "period": [manifest["start_date"], manifest["end_date_exclusive"]],
                "seed": manifest["seed"], "tables": tables}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="?", default=Path("dataset/pei-demo-2026q3-v1.zip"))
    result = audit(parser.parse_args().archive)
    print(json.dumps(result, indent=2))
    if any(table["unresolved_references"] for table in result["tables"].values()):
        raise SystemExit(1)
