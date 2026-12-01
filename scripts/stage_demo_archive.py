"""Validate and stage an immutable demo release in a dedicated PostgreSQL schema."""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

from psycopg.types.json import Jsonb

from backend.database import Database, write_transaction
from scripts.audit_demo_archive import audit, rows
from scripts.validate_v2_archive import validate as validate_v2


def stage(database, path):
    if not database.schema.startswith("pei_stage_"):
        raise ValueError("Для загрузки нужна выделенная схема с префиксом pei_stage_.")
    with path.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    with ZipFile(path) as archive:
        if archive.getinfo("manifest.json").file_size > 4 * 1024**2:
            raise ValueError("Слишком большой manifest.json.")
        manifest = json.loads(archive.read("manifest.json"))
        version = manifest.get("dataset_schema_version")
        if version not in (1, 2):
            raise ValueError("Неподдерживаемая версия архива.")
        if version == 1 and sum(item.file_size for item in archive.infolist()) > 512 * 1024**2:
            raise ValueError("Размер данных после распаковки превышает 512 МиБ.")
    dataset_id = manifest["dataset_id"]
    with database.connect() as connection, write_transaction(connection):
        connection.execute("""
            CREATE TABLE IF NOT EXISTS staged_release (
                dataset_id text PRIMARY KEY, checksum text NOT NULL, report jsonb NOT NULL
            );
            CREATE TABLE IF NOT EXISTS staged_fact (
                dataset_id text NOT NULL REFERENCES staged_release(dataset_id),
                table_name text NOT NULL, row_id text NOT NULL, payload jsonb NOT NULL,
                PRIMARY KEY (dataset_id, table_name, row_id)
            )
        """)
        connection.execute("ALTER TABLE staged_release ADD COLUMN IF NOT EXISTS manifest jsonb")
        connection.execute("ALTER TABLE staged_fact ADD COLUMN IF NOT EXISTS row_number bigint")
        connection.execute("""CREATE INDEX IF NOT EXISTS staged_fact_resource_day
            ON staged_fact (dataset_id, table_name, (payload->>'resource'), (payload->>'local_date'))
            WHERE payload ? 'resource' AND payload ? 'local_date'""")
        connection.execute("""CREATE INDEX IF NOT EXISTS staged_fact_charge_month
            ON staged_fact (dataset_id, table_name, (payload->>'period_start'))
            WHERE payload ? 'period_start'""")
        connection.execute("""CREATE INDEX IF NOT EXISTS staged_fact_reading_meter
            ON staged_fact (dataset_id, (payload->>'meter_id'))
            WHERE table_name = 'readings.csv' AND payload ? 'meter_id'""")
        prior = connection.execute(
            "SELECT checksum, manifest FROM staged_release WHERE dataset_id = %s", (dataset_id,)
        ).fetchone()
        if prior:
            if prior["checksum"] != checksum:
                raise ValueError("Такой dataset_id уже загружен с другой контрольной суммой.")
            if prior["manifest"] is not None:
                return {"dataset_id": dataset_id, "status": "unchanged"}
            connection.execute("DELETE FROM staged_fact WHERE dataset_id = %s", (dataset_id,))
            connection.execute("DELETE FROM staged_release WHERE dataset_id = %s", (dataset_id,))
        if version == 2:
            validate_v2(path)
        report = audit(path)
        if report["dataset_id"] != dataset_id or any(
            table["unresolved_references"] for table in report["tables"].values()
        ):
            raise ValueError("Архив изменился или содержит неразрешённые ссылки.")
        connection.execute(
            "INSERT INTO staged_release (dataset_id, checksum, report, manifest) VALUES (%s, %s, %s, %s)",
            (dataset_id, checksum, Jsonb(report), Jsonb(manifest))
        )
        with ZipFile(path) as archive, connection.cursor() as cursor, cursor.copy(
            "COPY staged_fact (dataset_id, table_name, row_id, payload, row_number) FROM STDIN"
        ) as writer:
            for name in report["tables"]:
                # Evaluation labels and malformed raw fixtures have no place in serving data.
                if name in {"ground_truth.csv", "raw_readings.csv"}:
                    continue
                for number, row in enumerate(rows(archive, name), 1):
                    writer.write_row((dataset_id, name, row["id"], Jsonb(row), number))
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != checksum:
                raise ValueError("Архив изменился во время загрузки.")
        connection.execute("""CREATE INDEX IF NOT EXISTS staged_fact_source_order
            ON staged_fact (dataset_id, table_name, row_number)""")
        connection.execute("""CREATE INDEX IF NOT EXISTS staged_fact_office_resource
            ON staged_fact (dataset_id, table_name, (payload->>'office_id'), (payload->>'resource'))
            WHERE payload ? 'office_id'""")
        connection.execute("""CREATE INDEX IF NOT EXISTS staged_fact_resource
            ON staged_fact (dataset_id, table_name, (payload->>'resource'))
            WHERE payload ? 'resource'""")
    return {"dataset_id": dataset_id, "status": "staged"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--schema", required=True, help="Схема вида pei_stage_<имя>")
    arguments = parser.parse_args()
    print(stage(Database(schema=arguments.schema), arguments.archive))
