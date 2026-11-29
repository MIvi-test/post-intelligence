"""Local SQLite registry with versioned office cards."""

from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class OfficeNotFound(LookupError):
    """A requested office is not in the registry."""


class OfficeConflict(ValueError):
    """A write conflicts with the currently stored version or identity."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS registry_office (
    id TEXT PRIMARY KEY,
    code_key TEXT NOT NULL UNIQUE,
    region_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    search_text TEXT NOT NULL,
    dataset_id TEXT,
    version INTEGER NOT NULL CHECK (version >= 1),
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS registry_office_filters
    ON registry_office (region_id, kind, status, code_key);
CREATE TABLE IF NOT EXISTS registry_revision (
    office_id TEXT NOT NULL REFERENCES registry_office(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    actor TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (office_id, version)
);
CREATE TABLE IF NOT EXISTS registry_archive (
    dataset_id TEXT PRIMARY KEY,
    loaded_at TEXT NOT NULL
);
"""

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
_TEXT_FIELDS = {
    "code": 100,
    "name": 180,
    "address_label": 360,
    "region_id": 80,
    "group_id": 120,
    "type": 100,
    "schedule": 200,
    "responsible_role": 120,
    "heating_type": 100,
    "timezone": 80,
    "status": 30,
}
_REQUIRED = frozenset(("code", "name", "region_id", "type", "timezone", "status"))
_NUMERIC_FIELDS = ("area_m2", "heated_area_m2", "floors", "lat", "lon")
_FIELDS = set(_TEXT_FIELDS) | set(_NUMERIC_FIELDS)
_DEFAULTS = {"status": "active", "timezone": "Europe/Moscow"}
_STATUSES = frozenset(("active", "temporarily_closed", "archived"))


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _clean_text(value, field, maximum, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"Поле {field} должно быть строкой.")
    value = value.strip()
    if required and not value:
        raise ValueError(f"Заполните поле {field}.")
    if len(value) > maximum:
        raise ValueError(f"Поле {field} должно содержать не более {maximum} символов.")
    return value


def _decimal(value, field, minimum, maximum, *, positive=False):
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError(f"Поле {field} должно быть числом.")
    try:
        text = str(value)
        if len(text) > 48:
            raise ValueError(f"Поле {field} содержит слишком много цифр.")
        number = Decimal(text)
    except InvalidOperation as error:
        raise ValueError(f"Поле {field} должно быть числом.") from error
    if not number.is_finite() or number < minimum or number > maximum or (positive and not number):
        raise ValueError(f"Поле {field} выходит за допустимые пределы.")
    # This also bounds the size of a fixed-point value before formatting.
    if number and number.as_tuple().exponent < -12:
        raise ValueError(f"Поле {field} допускает до 12 знаков после запятой.")
    if not number:
        return "0"
    upright = format(number, "f")
    return upright.rstrip("0").rstrip(".") if "." in upright else upright


def _normalize(payload):
    if not isinstance(payload, Mapping):
        raise ValueError("Карточка отделения должна быть объектом.")
    unknown = set(payload) - _FIELDS
    if unknown:
        raise ValueError("Неизвестные поля карточки: " + ", ".join(sorted(unknown)))
    result = {
        key: _clean_text(payload.get(key, _DEFAULTS.get(key)), key, limit, required=key in _REQUIRED)
        for key, limit in _TEXT_FIELDS.items()
    }
    if result["status"] not in _STATUSES:
        raise ValueError("Выберите действующий, временно закрытый или архивный статус.")
    try:
        ZoneInfo(result["timezone"])
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError("Укажите действующий часовой пояс IANA.") from error
    result["area_m2"] = _decimal(payload.get("area_m2"), "area_m2", 0, 10**8, positive=True)
    result["heated_area_m2"] = _decimal(payload.get("heated_area_m2"), "heated_area_m2", 0, 10**8)
    if result["heated_area_m2"] is not None and result["area_m2"] is not None:
        if Decimal(result["heated_area_m2"]) > Decimal(result["area_m2"]):
            raise ValueError("Отапливаемая площадь не может превышать общую.")
    floors = _decimal(payload.get("floors"), "floors", 1, 200)
    if floors is not None and "." in floors:
        raise ValueError("Этажность должна быть целым числом.")
    result["floors"] = int(floors) if floors is not None else None
    result["lat"] = _decimal(payload.get("lat"), "lat", -90, 90)
    result["lon"] = _decimal(payload.get("lon"), "lon", -180, 180)
    if (result["lat"] is None) != (result["lon"] is None):
        raise ValueError("Укажите обе координаты отделения.")
    return result


def _office_id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Идентификатор должен содержать только латиницу, цифры, точки, дефисы или подчёркивания.")
    return value


def _result(row):
    return {**json.loads(row["payload"]), "id": row["id"], "dataset_id": row["dataset_id"],
            "version": row["version"]}


class OfficeRegistry:
    """Store current cards and immutable revisions in a SQLite database."""

    def __init__(self, path: Path | str):
        self._db = sqlite3.connect(path, timeout=5)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_SCHEMA)

    def close(self):
        self._db.close()

    @contextmanager
    def _write(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise

    def _insert(self, office_id, data, dataset_id, actor, stamp):
        encoded = _json(data)
        self._db.execute(
            "INSERT INTO registry_office VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
            (office_id, data["code"].casefold(), data["region_id"], data["type"], data["status"],
             self._search_text(data), dataset_id, encoded),
        )
        self._db.execute(
            "INSERT INTO registry_revision VALUES (?, 1, ?, ?, ?)",
            (office_id, actor, stamp, encoded),
        )

    @staticmethod
    def _search_text(data):
        return "\n".join(data[key].casefold() for key in ("code", "name", "address_label"))

    def seed(self, rows: Iterable[Mapping], dataset_id: str) -> int:
        """Import a dataset once, preserving any current edited cards."""
        dataset_id = _clean_text(dataset_id, "dataset_id", 150, required=True)
        with self._write():
            if self._db.execute("SELECT 1 FROM registry_archive WHERE dataset_id = ?", (dataset_id,)).fetchone():
                return 0
            stamp = _utc_now()
            inserted = 0
            for row in rows:
                key = _office_id(row.get("id"))
                if self._db.execute("SELECT 1 FROM registry_office WHERE id = ?", (key,)).fetchone():
                    continue
                data = _normalize({field: row[field] for field in _FIELDS if field in row})
                self._insert(key, data, dataset_id, "seed:" + dataset_id, stamp)
                inserted += 1
            self._db.execute("INSERT INTO registry_archive VALUES (?, ?)", (dataset_id, stamp))
            return inserted

    @staticmethod
    def _where(*, query, region_id, kind, include_archived, status, scope_id, scope_region):
        conditions = []
        parameters = []
        if status is not None:
            if not isinstance(status, str) or status not in _STATUSES:
                raise ValueError("Неизвестный статус отделения.")
            conditions.append("status = ?")
            parameters.append(status)
        elif not include_archived:
            conditions.append("status != 'archived'")
        for column, match in (
            ("region_id", region_id), ("kind", kind), ("id", scope_id), ("region_id", scope_region),
        ):
            if match:
                conditions.append(f"{column} = ?")
                parameters.append(match)
        for token in _clean_text(query, "query", 400).casefold().split():
            conditions.append("instr(search_text, ?) > 0")
            parameters.append(token)
        return " WHERE " + " AND ".join(conditions) if conditions else "", parameters

    def list_offices(
        self, *, query="", region_id=None, kind=None, include_archived=False, status=None,
        limit=300, offset=0, scope_id=None, scope_region=None,
    ) -> list[dict]:
        if type(limit) is not int or type(offset) is not int or not 1 <= limit <= 500 or offset < 0:
            raise ValueError("Некорректные параметры страницы.")
        where, parameters = self._where(query=query, region_id=region_id, kind=kind,
                                        include_archived=include_archived, status=status,
                                        scope_id=scope_id, scope_region=scope_region)
        rows = self._db.execute(
            "SELECT * FROM registry_office" + where + " ORDER BY code_key, id LIMIT ? OFFSET ?",
            (*parameters, limit, offset),
        )
        return [_result(row) for row in rows]

    def count_offices(
        self, *, query="", region_id=None, kind=None, include_archived=False, status=None,
        scope_id=None, scope_region=None,
    ) -> int:
        where, parameters = self._where(query=query, region_id=region_id, kind=kind,
                                        include_archived=include_archived, status=status,
                                        scope_id=scope_id, scope_region=scope_region)
        return self._db.execute("SELECT COUNT(*) FROM registry_office" + where, parameters).fetchone()[0]

    def get(self, office_id: str) -> dict:
        row = self._db.execute("SELECT * FROM registry_office WHERE id = ?", (office_id,)).fetchone()
        if row is None:
            raise OfficeNotFound("Отделение не найдено.")
        return _result(row)

    def create(self, payload: Mapping, actor: str) -> dict:
        actor = _clean_text(actor, "actor", 120, required=True)
        if not isinstance(payload, Mapping):
            raise ValueError("Карточка отделения должна быть объектом.")
        data = _normalize({key: value for key, value in payload.items() if key != "id"})
        office_id = _office_id(payload["id"]) if "id" in payload else (
            data["code"] if _ID.fullmatch(data["code"]) else uuid4().hex
        )
        try:
            with self._write():
                self._insert(office_id, data, None, actor, _utc_now())
                return self.get(office_id)
        except sqlite3.IntegrityError as error:
            raise OfficeConflict("Отделение с таким кодом или идентификатором уже существует.") from error

    def update(self, office_id: str, payload: Mapping, expected_version: int, actor: str) -> dict:
        actor = _clean_text(actor, "actor", 120, required=True)
        if type(expected_version) is not int or expected_version < 1:
            raise ValueError("Укажите положительную версию карточки.")
        if not isinstance(payload, Mapping):
            raise ValueError("Изменения карточки должны быть объектом.")
        try:
            with self._write():
                current = self.get(office_id)
                if current["version"] != expected_version:
                    raise OfficeConflict("Карточка уже изменилась. Откройте актуальную версию.")
                before = {field: current[field] for field in _FIELDS}
                data = _normalize({**before, **payload})
                if data == before:
                    return current
                version = expected_version + 1
                stamp = _utc_now()
                encoded = _json(data)
                self._db.execute(
                    """UPDATE registry_office
                       SET code_key = ?, region_id = ?, kind = ?, status = ?,
                           search_text = ?, version = ?, payload = ?
                       WHERE id = ?""",
                    (data["code"].casefold(), data["region_id"], data["type"], data["status"],
                     self._search_text(data), version, encoded, office_id),
                )
                self._db.execute(
                    "INSERT INTO registry_revision VALUES (?, ?, ?, ?, ?)",
                    (office_id, version, actor, stamp, encoded),
                )
                return self.get(office_id)
        except sqlite3.IntegrityError as error:
            raise OfficeConflict("Отделение с таким кодом уже существует.") from error

    def history(self, office_id: str) -> list[dict]:
        office = self.get(office_id)
        rows = self._db.execute(
            """SELECT * FROM registry_revision WHERE office_id = ?
               ORDER BY version DESC""",
            (office_id,),
        )
        history = []
        valid_until = None
        for row in rows:
            history.append({
                "id": office_id, "dataset_id": office["dataset_id"], "version": row["version"],
                "actor": row["actor"], "valid_from": row["valid_from"], "valid_until": valid_until,
                **json.loads(row["payload"]),
            })
            valid_until = row["valid_from"]
        return history
