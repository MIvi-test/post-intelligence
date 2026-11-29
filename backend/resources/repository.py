"""Transactional storage for the standalone resource-accounting module."""

import hashlib
import json
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from io import StringIO
from typing import Any
from uuid import uuid4

from backend.database import Database, install_schema, write_transaction
from backend.resources.accounting import Meter, Reading, consumption, validate_reading
from backend.resources.interval_import import preview_mixed_csv


_SCHEMA = """
CREATE TABLE IF NOT EXISTS meter (
    id TEXT PRIMARY KEY,
    office_id TEXT NOT NULL,
    resource TEXT NOT NULL,
    unit TEXT NOT NULL,
    installed_at TEXT NOT NULL,
    removed_at TEXT,
    multiplier TEXT NOT NULL,
    rollover_modulus TEXT,
    serial TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('cumulative', 'interval')),
    parent_id TEXT REFERENCES meter(id),
    include_in_total INTEGER NOT NULL CHECK (include_in_total IN (0, 1)),
    verification_due TEXT
);
CREATE INDEX IF NOT EXISTS meter_office ON meter(office_id, resource);
CREATE TABLE IF NOT EXISTS reading (
    id TEXT PRIMARY KEY,
    meter_id TEXT NOT NULL REFERENCES meter(id),
    measured_at TEXT NOT NULL,
    interval_start TEXT,
    value TEXT NOT NULL,
    unit TEXT NOT NULL,
    rollover INTEGER NOT NULL CHECK (rollover IN (0, 1)),
    status TEXT NOT NULL CHECK (status IN ('draft', 'under_review', 'confirmed', 'rejected', 'superseded')),
    revision INTEGER NOT NULL,
    origin TEXT NOT NULL,
    author TEXT NOT NULL,
    created_at TEXT NOT NULL,
    evidence TEXT,
    replaces_id TEXT REFERENCES reading(id),
    UNIQUE(meter_id, measured_at, revision)
);
CREATE UNIQUE INDEX IF NOT EXISTS reading_confirmed
    ON reading(meter_id, measured_at) WHERE status = 'confirmed';
CREATE TABLE IF NOT EXISTS reading_event (
    sequence_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reading_id TEXT NOT NULL REFERENCES reading(id),
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reading_command (
    author TEXT NOT NULL,
    command_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    reading_id TEXT NOT NULL REFERENCES reading(id),
    PRIMARY KEY (author, command_key)
);
CREATE TABLE IF NOT EXISTS import_batch (
    id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    content TEXT NOT NULL,
    options TEXT NOT NULL,
    origin TEXT NOT NULL,
    result TEXT
);
CREATE TABLE IF NOT EXISTS meter_tariff (
    id TEXT NOT NULL,
    version INTEGER NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (id, version)
);
CREATE TABLE IF NOT EXISTS charge_calculation (
    id TEXT PRIMARY KEY,
    recorded_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class RegisteredMeter:
    meter: Meter
    serial: str
    kind: str = "cumulative"
    parent_id: str | None = None
    include_in_total: bool = True
    verification_due: str | None = None


def utc_text(value: datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("timestamps must have a UTC offset")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _now() -> str:
    return utc_text(datetime.now(timezone.utc))


def _reading(row: dict[str, Any]) -> Reading:
    return Reading(
        row["meter_id"], datetime.fromisoformat(row["measured_at"]),
        Decimal(row["value"]), row["unit"], bool(row["rollover"]),
    )


def _meter(row: dict[str, Any]) -> RegisteredMeter:
    return RegisteredMeter(
        Meter(
            row["id"], row["office_id"], row["resource"], row["unit"],
            datetime.fromisoformat(row["installed_at"]),
            datetime.fromisoformat(row["removed_at"]) if row["removed_at"] else None,
            Decimal(row["multiplier"]),
            Decimal(row["rollover_modulus"]) if row["rollover_modulus"] is not None else None,
        ),
        row["serial"], row["kind"], row["parent_id"], bool(row["include_in_total"]),
        row["verification_due"],
    )


class ResourceStore:
    def __init__(self, database: Database | None = None, *, dsn: str | None = None):
        if database is not None and dsn is not None:
            raise ValueError("choose a database or a DSN for a temporary resource store")
        self._owns_database = database is None
        self._database = Database(dsn).temporary() if database is None else database
        self.db = self._database.connect()
        try:
            install_schema(self.db, _SCHEMA)
        except BaseException:
            self.close()
            raise

    @classmethod
    @contextmanager
    def temporary(cls, database: Database | None = None):
        """Open an isolated resource store on the configured PostgreSQL server."""
        with closing(cls(dsn=database.dsn if database is not None else None)) as store:
            yield store

    def close(self) -> None:
        self.db.close()
        if self._owns_database:
            self._database.drop()
            self._owns_database = False

    def transaction(self):
        return write_transaction(self.db)

    def snapshot(self) -> dict[str, list[dict]]:
        """Copy the complete resource ledger from one consistent database state."""
        with self.transaction():
            return {
                "meter": self.db.execute('SELECT * FROM meter ORDER BY id COLLATE "C"').fetchall(),
                "reading": self.db.execute('SELECT * FROM reading ORDER BY id COLLATE "C"').fetchall(),
                "reading_event": self.db.execute(
                    """SELECT reading_id, status, actor, recorded_at
                       FROM reading_event ORDER BY sequence_id"""
                ).fetchall(),
                "reading_command": self.db.execute(
                    'SELECT * FROM reading_command ORDER BY author COLLATE "C", command_key COLLATE "C"'
                ).fetchall(),
                "import_batch": self.db.execute('SELECT * FROM import_batch ORDER BY id').fetchall(),
                "meter_tariff": self.tariff_versions(),
                "charge_calculation": self.db.execute(
                    'SELECT * FROM charge_calculation ORDER BY id'
                ).fetchall(),
            }

    def meters(self, office_id: str | None = None) -> list[RegisteredMeter]:
        if office_id is None:
            rows = self.db.execute('SELECT * FROM meter ORDER BY id COLLATE "C"')
        else:
            rows = self.db.execute('SELECT * FROM meter WHERE office_id = %s ORDER BY id COLLATE "C"', (office_id,))
        return [_meter(row) for row in rows]

    def get_meter(self, meter_id: str) -> RegisteredMeter:
        row = self.db.execute("SELECT * FROM meter WHERE id = %s", (meter_id,)).fetchone()
        if row is None:
            raise ValueError(f"unknown meter: {meter_id}")
        return _meter(row)

    def register_meter(self, entry: RegisteredMeter) -> None:
        with self.transaction():
            self._register_meter(entry)

    def _register_meter(self, entry: RegisteredMeter) -> None:
        meter = entry.meter
        if not all(isinstance(value, str) and value.strip() for value in (
            meter.id, meter.office_id, meter.resource, meter.unit, entry.serial,
        )):
            raise ValueError("meter id, office, resource, unit and serial are required")
        start = utc_text(meter.installed_at)
        end = utc_text(meter.removed_at) if meter.removed_at else None
        if end is not None and end <= start:
            raise ValueError("meter life must have positive duration")
        consumption(meter, [])
        if entry.kind not in ("cumulative", "interval"):
            raise ValueError("meter kind must be cumulative or interval")
        if entry.kind == "interval" and meter.rollover_modulus is not None:
            raise ValueError("interval meters do not have a rollover scale")
        if entry.verification_due is not None:
            datetime.strptime(entry.verification_due, "%Y-%m-%d")
        if entry.parent_id is not None:
            parent = self.get_meter(entry.parent_id)
            if (
                (parent.meter.office_id, parent.meter.resource, parent.meter.unit)
                != (meter.office_id, meter.resource, meter.unit)
            ):
                raise ValueError("parent meter must serve the same office, resource and unit")
            if entry.include_in_total:
                raise ValueError("submeter must be excluded from the primary total")
        self.db.execute(
            """INSERT INTO meter VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (meter.id, meter.office_id, meter.resource, meter.unit, start, end,
             str(meter.multiplier), str(meter.rollover_modulus) if meter.rollover_modulus else None,
             entry.serial, entry.kind, entry.parent_id, int(entry.include_in_total), entry.verification_due),
        )

    def replace_meter(self, previous_id: str, replacement: RegisteredMeter) -> None:
        with self.transaction():
            previous = self.get_meter(previous_id)
            old, new = previous.meter, replacement.meter
            boundary = utc_text(new.installed_at)
            if old.removed_at is not None or boundary <= utc_text(old.installed_at):
                raise ValueError("replacement requires an active meter and a later installation")
            if (old.office_id, old.resource, old.unit, previous.parent_id, previous.include_in_total) != (
                new.office_id, new.resource, new.unit, replacement.parent_id, replacement.include_in_total,
            ):
                raise ValueError("replacement must have the same office, resource and aggregation scope")
            if self.db.execute(
                """SELECT 1 FROM reading WHERE meter_id = %s AND measured_at > %s
                   AND status IN ('draft', 'under_review', 'confirmed')""", (previous_id, boundary)
            ).fetchone():
                raise ValueError("meter already has readings after the replacement date")
            self._register_meter(replacement)
            self.db.execute("UPDATE meter SET removed_at = %s WHERE id = %s", (boundary, previous_id))

    def readings(self, meter_id: str, *, confirmed_only: bool = False) -> list[dict]:
        where = " AND status = 'confirmed'" if confirmed_only else ""
        return [dict(row) for row in self.db.execute(
            f"SELECT * FROM reading WHERE meter_id = %s{where} ORDER BY measured_at, revision", (meter_id,)
        )]

    def reading_history(self, reading_id: str) -> list[dict]:
        return [dict(row) for row in self.db.execute(
            """SELECT reading_id, status, actor, recorded_at
               FROM reading_event WHERE reading_id = %s ORDER BY sequence_id""", (reading_id,),
        )]

    def submit_reading(
        self, reading: Reading, *, author: str, origin: str = "manual",
        interval_start: datetime | None = None, status: str = "under_review",
        evidence: str | None = None, replaces_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> str:
        if status not in ("draft", "under_review", "confirmed"):
            raise ValueError("new reading must be draft, under_review or confirmed")
        with self.transaction():
            if idempotency_key is None:
                return self._submit(reading, author, origin, interval_start, status, evidence, replaces_id)
            if not idempotency_key.strip():
                raise ValueError("idempotency key must not be empty")
            fingerprint = hashlib.sha256(json.dumps([
                reading.meter_id, utc_text(reading.measured_at), str(reading.value), reading.unit,
                reading.rollover, utc_text(interval_start) if interval_start else None,
                origin, status, evidence, replaces_id,
            ], separators=(",", ":")).encode()).hexdigest()
            command = self.db.execute(
                "SELECT * FROM reading_command WHERE author = %s AND command_key = %s",
                (author, idempotency_key),
            ).fetchone()
            if command is not None:
                if command["fingerprint"] != fingerprint:
                    raise ValueError("idempotency key is already used for a different reading")
                return command["reading_id"]
            reading_id = self._submit(reading, author, origin, interval_start, status, evidence, replaces_id)
            self.db.execute(
                "INSERT INTO reading_command VALUES (%s, %s, %s, %s)",
                (author, idempotency_key, fingerprint, reading_id),
            )
            return reading_id

    def _submit(
        self, reading, author, origin, interval_start, status, evidence, replaces_id,
        *, verified_import=False,
    ):
        if not author.strip():
            raise ValueError("reading author is required")
        entry = self.get_meter(reading.meter_id)
        end = utc_text(reading.measured_at)
        start = utc_text(interval_start) if interval_start is not None else None
        if entry.kind == "interval":
            if start is None or start >= end or start < utc_text(entry.meter.installed_at):
                raise ValueError("interval reading must have positive duration within meter life")
            if reading.rollover:
                raise ValueError("interval reading cannot mark rollover")
        elif start is not None:
            raise ValueError("cumulative reading cannot carry an interval start")
        validate_reading(entry.meter, reading)
        if reading.rollover and entry.meter.rollover_modulus is None:
            raise ValueError("rollover requires a configured meter scale")
        existing = self.db.execute(
            "SELECT * FROM reading WHERE meter_id = %s AND measured_at = %s ORDER BY revision DESC",
            (reading.meter_id, end),
        ).fetchall()
        for row in existing:
            if (
                row["status"] in ("confirmed", status)
                and Decimal(row["value"]) == reading.value and row["unit"] == reading.unit
                and bool(row["rollover"]) == reading.rollover and row["interval_start"] == start
                and (replaces_id is None or row["replaces_id"] == replaces_id)
            ):
                return row["id"]
        if replaces_id is not None:
            old = self._get_reading(replaces_id)
            if (old["meter_id"], old["measured_at"], old["status"]) != (
                reading.meter_id, end, "confirmed",
            ):
                raise ValueError("correction must name a confirmed reading at the same meter and time")
        revision = 1 if not existing else existing[0]["revision"] + 1
        reading_id = uuid4().hex
        first_status = "under_review" if status == "confirmed" else status
        self.db.execute(
            """INSERT INTO reading VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (reading_id, reading.meter_id, end, start, str(reading.value), reading.unit,
             int(reading.rollover), first_status, revision, origin, author, _now(), evidence, replaces_id),
        )
        self._event(reading_id, first_status, author)
        if status == "confirmed":
            if verified_import:
                self._set_status(reading_id, "confirmed", author)
            else:
                self._approve(self._get_reading(reading_id), author)
        return reading_id

    def _get_reading(self, reading_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM reading WHERE id = %s", (reading_id,)).fetchone()
        if row is None:
            raise ValueError("unknown reading")
        return row

    def _event(self, reading_id, status, actor):
        self.db.execute(
            """INSERT INTO reading_event (reading_id, status, actor, recorded_at)
               VALUES (%s, %s, %s, %s)""", (reading_id, status, actor, _now()),
        )

    def transition_reading(self, reading_id: str, status: str, actor: str) -> None:
        if not actor.strip():
            raise ValueError("actor is required")
        with self.transaction():
            row = self._get_reading(reading_id)
            current = row["status"]
            if current == status:
                return
            if current == "under_review" and status == "confirmed":
                self._approve(row, actor)
            elif (current, status) in {
                ("draft", "under_review"), ("draft", "rejected"), ("under_review", "rejected"),
            }:
                self._set_status(reading_id, status, actor)
            else:
                raise ValueError(f"invalid reading transition: {current} to {status}")

    def _set_status(self, reading_id, status, actor):
        self.db.execute("UPDATE reading SET status = %s WHERE id = %s", (status, reading_id))
        self._event(reading_id, status, actor)

    def _approve(self, row: dict[str, Any], actor: str) -> None:
        entry = self.get_meter(row["meter_id"])
        reading = _reading(row)
        validate_reading(entry.meter, reading)
        confirmed = self.readings(row["meter_id"], confirmed_only=True)
        same = next((item for item in confirmed if item["measured_at"] == row["measured_at"]), None)
        if (same["id"] if same else None) != row["replaces_id"]:
            raise ValueError("reading conflicts with the current confirmed revision")
        others = [other for other in confirmed if same is None or other["id"] != same["id"]]
        if entry.kind == "interval":
            if any(row["interval_start"] < other["measured_at"] and other["interval_start"] < row["measured_at"]
                   for other in others):
                raise ValueError("reading interval overlaps confirmed consumption")
        else:
            _, issues = consumption(entry.meter, [_reading(other) for other in others] + [reading])
            if issues:
                raise ValueError(issues[0])
        if same:
            self._set_status(same["id"], "superseded", actor)
        self._set_status(row["id"], "confirmed", actor)

    def _preview(self, content: str, options: dict):
        entries = [self.get_meter(meter_id) for meter_id in options["meter_ids"]]
        cumulative = {entry.meter.id: entry.meter for entry in entries if entry.kind == "cumulative"}
        intervals = {entry.meter.id: entry.meter for entry in entries if entry.kind == "interval"}
        known = [
            (_reading(item), datetime.fromisoformat(item["interval_start"]) if item["interval_start"] else None)
            for meter_id in options["meter_ids"] for item in self.readings(meter_id, confirmed_only=True)
        ]
        limit = options["max_increase"]
        return preview_mixed_csv(
            StringIO(content), cumulative, intervals, known,
            max_increase=Decimal(limit) if limit is not None else None,
        )

    def stage_import(
        self, content: str, *, office_id: str, actor: str, origin: str,
        max_increase: Decimal | None = None,
    ) -> tuple[str, dict]:
        if not actor.strip() or not office_id.strip():
            raise ValueError("actor and office are required")
        if origin not in ("csv", "xlsx", "manual"):
            raise ValueError("origin must be csv, xlsx or manual")
        with self.transaction():
            ids = [entry.meter.id for entry in self.meters(office_id)]
            if not ids:
                raise ValueError(f"no registered meters for office: {office_id}")
            options = {"meter_ids": ids, "max_increase": str(max_increase) if max_increase is not None else None}
            encoded = json.dumps(options, separators=(",", ":"))
            batch_id = hashlib.sha256(json.dumps(
                [actor, content, options, origin], ensure_ascii=False, separators=(",", ":")
            ).encode()).hexdigest()
            result = self.db.execute("SELECT result FROM import_batch WHERE id = %s", (batch_id,)).fetchone()
            if result is not None and result["result"] is not None:
                return batch_id, json.loads(result["result"])
            candidates, issues = self._preview(content, options)
            self.db.execute(
                """INSERT INTO import_batch (id, actor, content, options, origin)
                   VALUES (%s, %s, %s, %s, %s) ON CONFLICT(id) DO NOTHING""",
                (batch_id, actor, content, encoded, origin),
            )
            return batch_id, self._import_result(candidates, issues, applied=0, status="preview")

    @staticmethod
    def _import_result(candidates, issues, *, applied, status):
        return {"status": status, "candidates": len(candidates), "applied": applied,
                "rows": [
                    {"meter_id": row.meter_id, "measured_at": utc_text(row.measured_at),
                     "value": str(row.value), "unit": row.unit,
                     "interval_start": utc_text(start) if start is not None else None}
                    for row, start in candidates
                ],
                "issues": [{"line": issue.line, "message": issue.message, "severity": issue.severity} for issue in issues]}

    def confirm_import(self, batch_id: str, *, actor: str, atomic: bool = True, office_id: str | None = None) -> dict:
        with self.transaction():
            batch = self.db.execute(
                "SELECT * FROM import_batch WHERE id = %s AND actor = %s", (batch_id, actor),
            ).fetchone()
            if batch is None:
                raise ValueError("unknown import batch")
            options = json.loads(batch["options"])
            if office_id is not None and any(
                self.get_meter(meter_id).meter.office_id != office_id for meter_id in options["meter_ids"]
            ):
                raise LookupError("Партия не найдена для этого отделения.")
            if batch["result"] is not None:
                return json.loads(batch["result"])
            candidates, issues = self._preview(batch["content"], options)
            if atomic and any(issue.severity == "error" for issue in issues):
                return self._import_result(candidates, issues, applied=0, status="blocked")
            for reading, start in candidates:
                # The preview validated this batch against the confirmed readings
                # under this same write lock.
                self._submit(reading, actor, batch["origin"], start, "confirmed",
                             f"import:{batch_id}", None, verified_import=True)
            status = "partial" if any(issue.severity == "error" for issue in issues) else "confirmed"
            result = self._import_result(candidates, issues, applied=len(candidates), status=status)
            self.db.execute("UPDATE import_batch SET result = %s WHERE id = %s", (json.dumps(result), batch_id))
            return result

    def tariff_versions(self) -> list[dict]:
        return [dict(row) for row in self.db.execute('SELECT * FROM meter_tariff ORDER BY id COLLATE "C", version')]

    def save_tariff(self, tariff_id: str, payload: dict, *, validate) -> int:
        with self.transaction():
            encoded = json.dumps(payload, sort_keys=True, allow_nan=False)
            versions = self.tariff_versions()
            current = {item["id"]: item for item in versions}
            previous = current.get(tariff_id)
            if previous is not None and previous["payload"] == encoded:
                return previous["version"]
            version = previous["version"] + 1 if previous else 1
            validate(
                [(item["id"], item["version"], json.loads(item["payload"])) for item in current.values()
                 if item["id"] != tariff_id] + [(tariff_id, version, payload)]
            )
            self.db.execute("INSERT INTO meter_tariff VALUES (%s, %s, %s)", (tariff_id, version, encoded))
            return version

    def save_calculation(self, payload: dict) -> str:
        with self.transaction():
            calculation_id = uuid4().hex
            self.db.execute(
                "INSERT INTO charge_calculation VALUES (%s, %s, %s)",
                (calculation_id, _now(), json.dumps(payload, ensure_ascii=False, allow_nan=False)),
            )
            return calculation_id

    def get_calculation(self, calculation_id: str) -> dict:
        row = self.db.execute("SELECT * FROM charge_calculation WHERE id = %s", (calculation_id,)).fetchone()
        if row is None:
            raise ValueError("unknown calculation")
        return {"id": row["id"], "recorded_at": row["recorded_at"], **json.loads(row["payload"])}
