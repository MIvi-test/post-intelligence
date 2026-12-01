"""Read an immutable, validated v1 release from PostgreSQL."""

from contextlib import closing
from uuid import uuid4

from psycopg import sql


class PostgresArchiveSource:
    def __init__(self, database, dataset_id):
        if not database.schema.startswith("pei_stage_"):
            raise ValueError("Укажите отдельную схему архива с префиксом pei_stage_.")
        self.database = database
        self.dataset_id = dataset_id
        with database.connect() as connection:
            release = connection.execute(
                "SELECT manifest, report FROM staged_release WHERE dataset_id = %s",
                (dataset_id,),
            ).fetchone()
        if release is None or release["manifest"] is None:
            raise ValueError("Опубликованный архив не найден. Загрузите его командой stage_demo_archive.")
        self.manifest = release["manifest"]
        self.tables = set(release["report"]["tables"]) - {"ground_truth.csv", "raw_readings.csv"}

    def has_table(self, table):
        return f"{table}.csv" in self.tables

    def verify_table(self, table):
        if not self.has_table(table):
            raise KeyError(table)
        # The staging transaction verifies the original bytes before publication.
        return self.manifest["files"][f"{table}.csv"]["sha256"]

    def local_rows(self, table, first, last, filters):
        return self.rows(table, filters=filters, local_window=(first, last))

    def rows(self, table, *, filters=None, local_window=None):
        if not self.has_table(table):
            raise KeyError(table)
        conditions = [sql.SQL("dataset_id = %s"), sql.SQL("table_name = %s")]
        params = [self.dataset_id, f"{table}.csv"]
        for field, values in (filters or {}).items():
            # Match the fixture's text values. None never matches a CSV field.
            values = [value for value in values if isinstance(value, str)]
            if not values:
                return
            name = sql.Literal(field)
            conditions.append(sql.SQL("payload ? {} AND payload->>{} = ANY(%s)").format(name, name))
            params.append(values)
        if local_window is not None:
            conditions.append(sql.SQL("payload ? 'local_date' AND "
                                      "payload->>'local_date' >= %s AND payload->>'local_date' < %s"))
            params.extend(local_window)
        query = sql.SQL("SELECT payload FROM staged_fact WHERE {} ORDER BY row_number").format(
            sql.SQL(" AND ").join(conditions),
        )
        with closing(self.database.connect()) as connection, connection.transaction(), connection.cursor(
            name=f"archive_{uuid4().hex}",
        ) as cursor:
            cursor.itersize = 4096
            cursor.execute(query, params)
            for record in cursor:
                yield record["payload"]
