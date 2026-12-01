"""Validate and stage the immutable v1 fixture in a dedicated PostgreSQL schema."""

import argparse
import hashlib
from pathlib import Path
from zipfile import ZipFile

from psycopg.types.json import Jsonb

from backend.database import Database, write_transaction
from scripts.audit_demo_archive import audit, rows


def stage(database, path):
    if not database.schema.startswith("pei_stage_"):
        raise ValueError("Для загрузки нужна выделенная схема с префиксом pei_stage_.")
    with path.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    with ZipFile(path) as archive:
        if sum(item.file_size for item in archive.infolist()) > 512 * 1024**2:
            raise ValueError("Размер данных после распаковки превышает 512 МиБ.")
    report = audit(path)
    if report["schema_version"] != 1:
        raise ValueError("Этот загрузчик принимает только архив схемы v1.")
    if any(table["unresolved_references"] for table in report["tables"].values()):
        raise ValueError("Архив содержит неразрешённые ссылки.")
    dataset_id = report["dataset_id"]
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
        prior = connection.execute(
            "SELECT checksum FROM staged_release WHERE dataset_id = %s", (dataset_id,)
        ).fetchone()
        if prior:
            if prior["checksum"] != checksum:
                raise ValueError("Такой dataset_id уже загружен с другой контрольной суммой.")
            return {"dataset_id": dataset_id, "status": "unchanged"}
        connection.execute(
            "INSERT INTO staged_release VALUES (%s, %s, %s)", (dataset_id, checksum, Jsonb(report))
        )
        with ZipFile(path) as archive, connection.cursor() as cursor, cursor.copy(
            "COPY staged_fact (dataset_id, table_name, row_id, payload) FROM STDIN"
        ) as writer:
            for name in report["tables"]:
                # Evaluation labels and malformed raw fixtures have no place in serving data.
                if name in {"ground_truth.csv", "raw_readings.csv"}:
                    continue
                for row in rows(archive, name):
                    writer.write_row((dataset_id, name, row["id"], Jsonb(row)))
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != checksum:
                raise ValueError("Архив изменился во время загрузки.")
    return {"dataset_id": dataset_id, "status": "staged"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--schema", required=True, help="Схема вида pei_stage_<имя>")
    arguments = parser.parse_args()
    print(stage(Database(schema=arguments.schema), arguments.archive))
