"""Persist confirmed demo imports together with the exact report and ledger."""

import json
import re
from datetime import timezone

from backend.database import Database, install_schema
from demo.energy_workflow import _encode


TOKEN = re.compile(r"[a-f0-9]{32}\Z")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS published_import (
    token TEXT PRIMARY KEY,
    office_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    source TEXT NOT NULL,
    saved_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    receipt JSONB NOT NULL,
    report JSONB NOT NULL,
    ledger JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS published_import_office
    ON published_import (office_id, saved_at DESC, token DESC);
"""


class ImportHistory:
    def __init__(self, database: Database):
        self._db = database.connect()
        try:
            install_schema(self._db, _SCHEMA)
        except BaseException:
            self._db.close()
            raise

    def close(self):
        self._db.close()

    @staticmethod
    def _validate_token(token):
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise LookupError("Импорт не найден.")

    def save(self, token, office_id, mode, source, store, receipt, report):
        self._validate_token(token)
        row = self._db.execute(
            """INSERT INTO published_import (token, office_id, mode, source, receipt, report, ledger)
               VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb)
               ON CONFLICT (token) DO NOTHING RETURNING token""",
            (token, office_id, mode, source,
             json.dumps(receipt, ensure_ascii=False, default=_encode, allow_nan=False),
             json.dumps(report, ensure_ascii=False, default=_encode, allow_nan=False),
             json.dumps(store.snapshot(), ensure_ascii=False, allow_nan=False)),
        ).fetchone()
        if row is None:
            raise FileExistsError("Импорт с таким идентификатором уже сохранён.")

    def get(self, token):
        self._validate_token(token)
        row = self._db.execute(
            """SELECT token, office_id, mode, source, saved_at, receipt, report
               FROM published_import WHERE token = %s""", (token,),
        ).fetchone()
        if row is None:
            raise LookupError("Импорт не найден.")
        row["saved_at"] = row["saved_at"].astimezone(timezone.utc).isoformat()
        return row

    def list(self, office_id, *, limit=20):
        rows = self._db.execute(
            """SELECT token, office_id, mode, source, saved_at,
                      receipt -> 'applied' AS applied, receipt -> 'status' AS status,
                      report -> 'resource' AS resource, report #> '{accounting,resource}' AS accounting_resource
               FROM published_import WHERE office_id = %s
               ORDER BY saved_at DESC, token DESC LIMIT %s""",
            (office_id, limit),
        ).fetchall()
        for row in rows:
            row["saved_at"] = row["saved_at"].astimezone(timezone.utc).isoformat()
            accounting_resource = row.pop("accounting_resource")
            row["resource"] = row["resource"] or accounting_resource
        return rows
