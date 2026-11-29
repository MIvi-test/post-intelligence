"""Local demonstration storage for immutable, materialized simulation results.

The caller must determine the currently authorized office IDs before every read.
This adapter stores the complete JSON result, including its snapshot and versions;
it does not provide the production run lifecycle or a shared database schema.
"""

import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


RUN_ID = re.compile(r"[a-f0-9]{32}")


class SimulationHistory:
    def __init__(self, path: Path | str, dataset_id: str):
        if not isinstance(dataset_id, str) or not dataset_id:
            raise ValueError("dataset_id must be a nonempty string")
        self.dataset_id = dataset_id
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._db:
            self._db.execute("""CREATE TABLE IF NOT EXISTS simulation_history (
                id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, owner TEXT NOT NULL,
                office_id TEXT NOT NULL, as_of TEXT NOT NULL, created_at TEXT NOT NULL,
                rerun_of TEXT, forecast_only INTEGER NOT NULL, result_json TEXT NOT NULL
            )""")
            self._db.execute("""CREATE INDEX IF NOT EXISTS simulation_history_scope
                ON simulation_history(dataset_id, owner, office_id, created_at DESC, id DESC)""")

    def close(self):
        with self._lock:
            self._db.close()

    @staticmethod
    def _summary(row):
        return {"id": row["id"], "office_id": row["office_id"],
                "as_of": row["as_of"], "created_at": row["created_at"],
                "rerun_of": row["rerun_of"], "forecast_only": bool(row["forecast_only"])}

    @staticmethod
    def _scope(office_ids):
        if isinstance(office_ids, (str, bytes)):
            raise ValueError("office_ids must be a collection of IDs")
        ids = list(office_ids)
        if len(ids) > 500 or any(not isinstance(item, str) or not item for item in ids):
            raise ValueError("office_ids must contain at most 500 nonempty IDs")
        return ids

    def save(self, result: dict, *, owner: str, rerun_of: str | None = None):
        if not isinstance(owner, str) or not owner:
            raise ValueError("owner must be a nonempty string")
        office_id = result["office_id"]
        as_of = result["period"]["start"]
        if not isinstance(office_id, str) or not office_id or not isinstance(as_of, str) or not as_of:
            raise ValueError("result must contain an office ID and period start")
        if not isinstance(result.get("forecast_only"), bool):
            raise ValueError("result must contain a boolean forecast_only")
        result_json = json.dumps(result, ensure_ascii=False, allow_nan=False)
        run = {"id": uuid4().hex, "office_id": office_id, "as_of": as_of,
               "created_at": datetime.now(timezone.utc).isoformat(), "rerun_of": rerun_of,
               "forecast_only": result["forecast_only"]}
        with self._lock, self._db:
            if rerun_of is not None:
                parent = self._db.execute(
                    "SELECT id FROM simulation_history WHERE id = ? AND dataset_id = ? AND owner = ? AND office_id = ?",
                    (rerun_of, self.dataset_id, owner, office_id),
                ).fetchone()
                if parent is None:
                    raise LookupError("Запуск не найден.")
            self._db.execute("""INSERT INTO simulation_history
                (id, dataset_id, owner, office_id, as_of, created_at, rerun_of, forecast_only, result_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run["id"], self.dataset_id, owner, office_id, as_of, run["created_at"],
                 rerun_of, int(run["forecast_only"]), result_json))
        return run

    def list_runs(self, owner, office_ids, *, offset=0, limit=30):
        ids = self._scope(office_ids)
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("offset must be nonnegative and limit must be between 1 and 100")
        if not ids:
            return []
        marks = ",".join("?" for _ in ids)
        with self._lock:
            rows = self._db.execute(
                "SELECT id, office_id, as_of, created_at, rerun_of, forecast_only FROM simulation_history "
                f"WHERE dataset_id = ? AND owner = ? AND office_id IN ({marks}) "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (self.dataset_id, owner, *ids, limit, offset),
            ).fetchall()
        return [self._summary(row) for row in rows]

    def get(self, run_id, *, owner, office_ids):
        if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
            raise LookupError("Запуск не найден.")
        ids = self._scope(office_ids)
        if not ids:
            raise LookupError("Запуск не найден.")
        marks = ",".join("?" for _ in ids)
        with self._lock:
            row = self._db.execute(
                f"SELECT * FROM simulation_history WHERE id = ? AND dataset_id = ? AND owner = ? AND office_id IN ({marks})",
                (run_id, self.dataset_id, owner, *ids),
            ).fetchone()
        if row is None:
            raise LookupError("Запуск не найден.")
        return {"run": self._summary(row), "result": json.loads(row["result_json"])}
