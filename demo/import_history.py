"""Persist confirmed demo imports together with the exact report and ledger."""

import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from demo.energy_workflow import _encode


TOKEN = re.compile(r"[a-f0-9]{32}\Z")
_SCHEMA = """
CREATE TABLE published_import (
    token TEXT PRIMARY KEY,
    office_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    source TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    receipt TEXT NOT NULL,
    report TEXT NOT NULL
)
"""


class ImportHistory:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _file(self, token):
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise LookupError("Импорт не найден.")
        return self.root / f"{token}.sqlite3"

    @staticmethod
    def _readonly(path):
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def save(self, token, office_id, mode, source, store, receipt, report):
        path = self._file(token)
        if path.exists():
            raise FileExistsError("Импорт с таким идентификатором уже сохранён.")
        with NamedTemporaryFile(dir=self.root, prefix=".pending-", delete=False) as file:
            pending = Path(file.name)
        try:
            with closing(sqlite3.connect(pending)) as connection:
                store.db.backup(connection)
                with connection:
                    connection.execute(_SCHEMA)
                    connection.execute(
                        "INSERT INTO published_import VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (token, office_id, mode, source, datetime.now(timezone.utc).isoformat(),
                         json.dumps(receipt, ensure_ascii=False, default=_encode, allow_nan=False),
                         json.dumps(report, ensure_ascii=False, default=_encode, allow_nan=False)),
                    )
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)

    def get(self, token):
        path = self._file(token)
        if not path.is_file():
            raise LookupError("Импорт не найден.")
        with closing(self._readonly(path)) as db:
            row = db.execute("SELECT * FROM published_import WHERE token = ?", (token,)).fetchone()
        result = dict(row)
        result["receipt"] = json.loads(result["receipt"])
        result["report"] = json.loads(result["report"])
        return result

    def list(self, office_id, *, limit=20):
        summaries = []
        files = sorted(self.root.glob("*.sqlite3"), key=lambda entry: entry.stat().st_mtime_ns, reverse=True)
        for path in files:
            if TOKEN.fullmatch(path.stem) is None:
                continue
            with closing(self._readonly(path)) as db:
                row = db.execute(
                    """SELECT token, office_id, mode, source, saved_at, receipt, report
                       FROM published_import WHERE office_id = ?""", (office_id,),
                ).fetchone()
            if row is not None:
                summary = dict(row)
                receipt = json.loads(summary.pop("receipt"))
                report = json.loads(summary.pop("report"))
                resource = report.get("resource") or report.get("accounting", {}).get("resource")
                summaries.append({**summary, "resource": resource,
                                  "applied": receipt["applied"], "status": receipt["status"]})
            if len(summaries) >= limit:
                break
        return summaries
