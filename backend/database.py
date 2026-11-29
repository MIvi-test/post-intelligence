"""PostgreSQL connection and transaction policy for PEI repositories."""

import os
import re
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg import DatabaseError, IntegrityError, sql
from psycopg.rows import dict_row


class Database:
    """A namespace on a PostgreSQL server, optionally owned by one temporary run."""

    def __init__(self, dsn=None, *, schema=None, _temporary=False):
        self.dsn = os.environ.get("PEI_DATABASE_URL", "") if dsn is None else dsn
        self.schema = os.environ.get("PEI_DB_SCHEMA", "pei_demo") if schema is None else schema
        if not isinstance(self.schema, str) or not re.fullmatch(r"(?!pg_)[a-z][a-z0-9_]{0,62}", self.schema):
            raise ValueError("Имя схемы PostgreSQL должно содержать 1–63 строчных латинских символа, цифры или подчёркивание.")
        self._temporary = _temporary

    def temporary(self):
        return Database(self.dsn, schema=f"pei_tmp_{uuid4().hex}", _temporary=True)

    def _open(self):
        return psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row, connect_timeout=5,
                               application_name="post-energy-intelligence")

    def connect(self):
        connection = self._open()
        try:
            exists = "SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = %s) AS present"
            if not connection.execute(exists, (self.schema,)).fetchone()["present"]:
                with connection.transaction():
                    connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (self.schema,))
                    connection.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(self.schema)))
            connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(self.schema)))
        except BaseException:
            connection.close()
            raise
        return connection

    def drop(self):
        if not self._temporary:
            raise ValueError("Удалять можно только временную схему этого запуска.")
        with self._open() as connection:
            connection.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema)))


@contextmanager
def write_transaction(connection):
    """Serialize read-modify-write operations on one workspace schema."""
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(current_schema(), 0))")
        yield


def install_schema(connection, statements):
    with write_transaction(connection):
        connection.execute(statements)
