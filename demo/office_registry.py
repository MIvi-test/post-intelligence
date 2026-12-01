"""Local PostgreSQL registry with versioned office cards."""

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import re
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.database import Database, IntegrityError, install_schema, write_transaction


class OfficeNotFound(LookupError):
    """A requested office is not in the registry."""


class OfficeConflict(ValueError):
    """A write conflicts with the currently stored version or identity."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS registry_office (
    id TEXT COLLATE "C" PRIMARY KEY,
    code_key TEXT COLLATE "C" NOT NULL UNIQUE,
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
    office_id TEXT COLLATE "C" NOT NULL REFERENCES registry_office(id),
    version INTEGER NOT NULL CHECK (version >= 1),
    actor TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (office_id, version)
);
CREATE TABLE IF NOT EXISTS registry_field (
    key TEXT PRIMARY KEY,
    version INT NOT NULL,
    payload JSONB NOT NULL
);
CREATE TABLE IF NOT EXISTS registry_dictionary (
    key TEXT PRIMARY KEY,
    version INT NOT NULL,
    payload JSONB NOT NULL
);
CREATE TABLE IF NOT EXISTS registry_office_photo (
    office_id TEXT COLLATE "C" PRIMARY KEY REFERENCES registry_office(id),
    photo_id TEXT NOT NULL,
    content BYTEA NOT NULL,
    actor TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS registry_archive (
    dataset_id TEXT PRIMARY KEY,
    loaded_at TEXT NOT NULL
);
"""

OFFICE_TYPE_DICTIONARY = "office_types"
_OFFICE_TYPES = {
    "rural_small": "Малое сельское",
    "settlement": "Поселковое",
    "urban_medium": "Среднее городское",
    "urban_large": "Крупное городское",
    "postal_office": "Почтовое отделение",
}

_WORK_TYPES = {
    "cleaning": "Уборка", "maintenance": "Техническое обслуживание", "verification": "Поверка",
    "repair": "Ремонт", "inspection": "Осмотр", "diagnosis": "Диагностика", "modernization": "Модернизация",
}
_EQUIPMENT_TYPES = {
    "ventilation": "Вентиляция",
    "computer": "Компьютер",
    "lighting": "Освещение",
    "pc": "Компьютер",
    "pos": "Касса",
    "scanner": "Сканер",
    "convector": "Конвектор",
    "hvac": "Кондиционер",
    "printer": "Принтер",
    "scales": "Весы",
    "network": "Сетевое оборудование",
    "ups": "ИБП",
    "security": "Охранное оборудование",
    "kettle": "Чайник",
    "gas_boiler": "Газовый котёл",
    "heat_exchanger": "Теплообменник",
    "fan": "Вентилятор",
    "water_heater": "Водонагреватель",
    "pump": "Насос",
}
_RESOURCE_NAMES = {
    "electricity": "Электроэнергия", "heat": "Тепло", "water": "Вода", "gas": "Газ",
}
_STANDARD_DICTIONARIES = {
    OFFICE_TYPE_DICTIONARY: ("Типы отделений", _OFFICE_TYPES),
    "work_types": ("Виды работ", _WORK_TYPES),
    "equipment_types": ("Типы оборудования", _EQUIPMENT_TYPES),
    "resource_names": ("Названия ресурсов", _RESOURCE_NAMES),
}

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
    "responsible_name": 180,
    "responsible_login": 100,
    "heating_type": 100,
    "timezone": 80,
    "status": 30,
    "source_url": 500,
}
_REQUIRED = frozenset(("code", "name", "region_id", "type", "timezone", "status"))
_NUMERIC_FIELDS = ("area_m2", "heated_area_m2", "floors", "lat", "lon")
_FIELDS = set(_TEXT_FIELDS) | set(_NUMERIC_FIELDS) | {"weekly_schedule", "schedule_exceptions"}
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


_CONFIG_KEY = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")
_FIELD_TYPES = {"text", "number", "date", "boolean", "dictionary"}


def _config_key(key):
    if not isinstance(key, str) or not _CONFIG_KEY.fullmatch(key):
        raise ValueError("Ключ должен начинаться со строчной латинской буквы и содержать до 40 букв, цифр или подчёркиваний.")
    return key


def _field_value(field, value, dictionaries):
    label = field["label"]
    if value is None or value == "":
        return None
    match field["type"]:
        case "text":
            return _clean_text(value, label, 500) or None
        case "number":
            return _decimal(value, label, -10**12, 10**12)
        case "date":
            if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ValueError(f"Поле «{label}» должно быть датой.")
            return date.fromisoformat(value).isoformat()
        case "boolean":
            if type(value) is bool:
                return value
            raise ValueError(f"Поле «{label}» принимает только да или нет.")
        case "dictionary":
            if isinstance(value, str) and value in dictionaries[field["dictionary"]]["options"]:
                return value
            raise ValueError(f"Поле «{label}» должно содержать значение из справочника.")
    raise ValueError("Неизвестный тип поля.")


def _schedule_intervals(value):
    if not isinstance(value, list) or len(value) > 24:
        raise ValueError("Интервалы графика должны быть списком (не более 24).")
    result = []
    for interval in value:
        if not isinstance(interval, Mapping) or set(interval) != {"start", "end", "next_day"}:
            raise ValueError("Для интервала укажите начало, конец и признак следующего дня.")
        start, end, next_day = interval["start"], interval["end"], interval["next_day"]
        if (not isinstance(start, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", start)
                or not isinstance(end, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", end)
                or type(next_day) is not bool):
            raise ValueError("Укажите время в формате ЧЧ:ММ и признак следующего дня.")
        a = int(start[:2]) * 60 + int(start[3:])
        b = int(end[:2]) * 60 + int(end[3:]) + (1440 if next_day else 0)
        if b <= a or b - a > 1440:
            raise ValueError("Конец интервала должен быть после начала; максимум 24 часа.")
        result.append({"start": start, "end": end, "next_day": next_day})
    return result


def _validate_overlap(days, cyclic=False):
    spans = []
    for day, intervals in enumerate(days):
        for interval in intervals:
            a = day * 1440 + int(interval["start"][:2]) * 60 + int(interval["start"][3:])
            b = day * 1440 + int(interval["end"][:2]) * 60 + int(interval["end"][3:]) + (1440 if interval["next_day"] else 0)
            spans.append((a, b))
            if cyclic and b > 7 * 1440:
                spans.append((a - 7 * 1440, b - 7 * 1440))
    spans.sort()
    if any(right[0] < left[1] for left, right in zip(spans, spans[1:])):
        raise ValueError("Интервалы графика пересекаются.")


def _legacy_schedule(text):
    # Only the unambiguous daily form is migrated automatically; retain all source text.
    match = re.fullmatch(r"\s*(?:ежедневно|ежедн\.)\s+(\d{2}:\d{2})\s*[–-]\s*(\d{2}:\d{2})\s*", text or "", re.IGNORECASE)
    if not match:
        return None
    try:
        intervals = _schedule_intervals([{"start": match[1], "end": match[2], "next_day": False}])
        return [list(intervals) for _ in range(7)]
    except ValueError:
        return None


def _schedule_fields(payload):
    weekly = payload.get("weekly_schedule")
    if weekly is None:
        weekly = _legacy_schedule(payload.get("schedule", ""))
    else:
        if not isinstance(weekly, list) or len(weekly) != 7:
            raise ValueError("Недельный график должен содержать семь дней с понедельника.")
        weekly = [_schedule_intervals(day) for day in weekly]
        _validate_overlap(weekly, cyclic=True)
    exceptions = payload.get("schedule_exceptions", [])
    if not isinstance(exceptions, list) or len(exceptions) > 366:
        raise ValueError("Исключения графика должны быть списком (не более 366).")
    clean = []
    seen = set()
    for entry in exceptions:
        if not isinstance(entry, Mapping) or set(entry) != {"date", "intervals"}:
            raise ValueError("Для исключения укажите дату и интервалы.")
        try:
            day = date.fromisoformat(entry["date"]).isoformat()
        except (TypeError, ValueError) as error:
            raise ValueError("Укажите корректную дату исключения.") from error
        if day in seen:
            raise ValueError("Даты исключений не должны повторяться.")
        seen.add(day)
        intervals = _schedule_intervals(entry["intervals"])
        _validate_overlap([intervals])
        clean.append({"date": day, "intervals": intervals})
    if weekly is not None:
        overrides = {date.fromisoformat(row["date"]): row["intervals"] for row in clean}
        for day in overrides:
            for first in (day - timedelta(days=1) if day > date.min else day, day):
                if first == date.max:
                    continue
                second = first + timedelta(days=1)
                _validate_overlap([overrides.get(first, weekly[first.weekday()]),
                                   overrides.get(second, weekly[second.weekday()])])
    return weekly, sorted(clean, key=lambda row: row["date"])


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
    if source_url := result["source_url"]:
        try:
            link = urlsplit(source_url)
            _ = link.port
            valid = (link.scheme == "https" and link.hostname and link.username is None
                     and not any(ord(char) < 33 or ord(char) == 127 or char.isspace() or char == "\\" for char in source_url))
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Укажите HTTPS-ссылку на источник без учётных данных.")
    try:
        ZoneInfo(result["timezone"])
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError("Укажите действующий часовой пояс IANA.") from error
    result["weekly_schedule"], result["schedule_exceptions"] = _schedule_fields(payload)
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
    data = json.loads(row["payload"])
    if "weekly_schedule" not in data:
        data["weekly_schedule"], data["schedule_exceptions"] = _schedule_fields(data)
    return {**data, "id": row["id"], "dataset_id": row["dataset_id"],
            "version": row["version"]}


class OfficeRegistry:
    """Store current cards and immutable revisions in a PostgreSQL database."""

    def __init__(self, database: Database):
        self._db = database.connect()
        try:
            install_schema(self._db, _SCHEMA)
            for key, (label, options) in _STANDARD_DICTIONARIES.items():
                self._db.execute("""
                    INSERT INTO registry_dictionary (key, version, payload) VALUES (%s, 1, %s::jsonb)
                    ON CONFLICT (key) DO NOTHING
                """, (key, _json({"label": label, "options": options, "option_order": list(options)})))
        except BaseException:
            self._db.close()
            raise

    def close(self):
        self._db.close()

    def transaction(self):
        return write_transaction(self._db)

    def _insert(self, office_id, data, dataset_id, actor, stamp):
        encoded = _json(data)
        self._db.execute(
            "INSERT INTO registry_office VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s)",
            (office_id, data["code"].casefold(), data["region_id"], data["type"], data["status"],
             self._search_text(data), dataset_id, encoded),
        )
        self._db.execute(
            "INSERT INTO registry_revision VALUES (%s, 1, %s, %s, %s)",
            (office_id, actor, stamp, encoded),
        )

    @staticmethod
    def _search_text(data):
        return "\n".join(data[key].casefold() for key in ("code", "name", "address_label"))

    def seed(self, rows: Iterable[Mapping], dataset_id: str) -> int:
        """Import a dataset once, preserving any current edited cards."""
        dataset_id = _clean_text(dataset_id, "dataset_id", 150, required=True)
        with write_transaction(self._db):
            if self._db.execute("SELECT 1 FROM registry_archive WHERE dataset_id = %s", (dataset_id,)).fetchone():
                return 0
            stamp = _utc_now()
            inserted = 0
            for row in rows:
                key = _office_id(row.get("id"))
                if self._db.execute("SELECT 1 FROM registry_office WHERE id = %s", (key,)).fetchone():
                    continue
                data = _normalize({field: row[field] for field in _FIELDS if field in row})
                self._insert(key, data, dataset_id, "seed:" + dataset_id, stamp)
                inserted += 1
            self._db.execute("INSERT INTO registry_archive VALUES (%s, %s)", (dataset_id, stamp))
            return inserted

    @staticmethod
    def _where(*, query, region_id, kind, include_archived, status, group_id=None, scope_id=None, scope_region=None, custom=None, working_only=False):
        conditions = []
        parameters = []
        if working_only:
            conditions.append("dataset_id IS NULL")
        if status is not None:
            if not isinstance(status, str) or status not in _STATUSES:
                raise ValueError("Неизвестный статус отделения.")
            conditions.append("status = %s")
            parameters.append(status)
        if working_only or (status is None and not include_archived):
            conditions.append("status != 'archived'")
        for column, match in (
            ("region_id", region_id), ("kind", kind), ("id", scope_id), ("region_id", scope_region),
        ):
            if match:
                conditions.append(f"{column} = %s")
                parameters.append(match)
        if group_id:
            conditions.append("payload::jsonb ->> 'group_id' = %s")
            parameters.append(group_id)
        for token in _clean_text(query, "query", 400).casefold().split():
            office_number = re.fullmatch(r"(?:ops|опс)[-‐‑–—]?0*([0-9]+)", token)
            if office_number:
                conditions.append("(strpos(search_text, %s) > 0 OR code_key ~ %s OR lower(id) ~ %s)")
                pattern = r"(^|-)ops-0*" + office_number[1] + "$"
                parameters.extend((token, pattern, pattern))
            else:
                conditions.append("strpos(search_text, %s) > 0")
                parameters.append(token)
        if custom is not None:
            field, value = custom
            conditions.append("(payload::jsonb -> 'custom_fields' -> %s::text) = %s::jsonb")
            parameters.extend((field, _json(value)))
        return " WHERE " + " AND ".join(conditions) if conditions else "", parameters

    def list_offices(
        self, *, query="", region_id=None, group_id=None, kind=None, include_archived=False, status=None,
        limit=300, offset=0, scope_id=None, scope_region=None, custom=None, working_only=False,
    ) -> list[dict]:
        if type(limit) is not int or type(offset) is not int or not 1 <= limit <= 500 or offset < 0:
            raise ValueError("Некорректные параметры страницы.")
        where, parameters = self._where(query=query, region_id=region_id, group_id=group_id, kind=kind,
                                        include_archived=include_archived, status=status,
                                        scope_id=scope_id, scope_region=scope_region, custom=custom, working_only=working_only)
        rows = self._db.execute(
            "SELECT * FROM registry_office" + where + " ORDER BY code_key, id LIMIT %s OFFSET %s",
            (*parameters, limit, offset),
        )
        return [_result(row) for row in rows]

    def count_offices(
        self, *, query="", region_id=None, group_id=None, kind=None, include_archived=False, status=None,
        scope_id=None, scope_region=None, custom=None, working_only=False,
    ) -> int:
        where, parameters = self._where(query=query, region_id=region_id, group_id=group_id, kind=kind,
                                        include_archived=include_archived, status=status,
                                        scope_id=scope_id, scope_region=scope_region, custom=custom, working_only=working_only)
        row = self._db.execute(
            "SELECT COUNT(*) AS total FROM registry_office" + where, parameters,
        ).fetchone()
        return row["total"]

    def export_offices(self, **filters):
        where, parameters = self._where(**filters)
        rows = self._db.execute("SELECT * FROM registry_office" + where + " ORDER BY code_key, id", parameters)
        return (_result(row) for row in rows)

    def custom_filter(self, key, raw):
        config = self.configuration()
        field = next((row for row in config["fields"] if row["key"] == key and not row["archived"]), None)
        if field is None:
            raise ValueError("Выберите действующее дополнительное поле.")
        if field["type"] == "boolean":
            if raw not in ("true", "false"):
                raise ValueError("Для фильтра выберите да или нет.")
            raw = raw == "true"
        dictionaries = {row["key"]: row for row in config["dictionaries"]}
        value = _field_value(field, raw, dictionaries)
        if value is None:
            raise ValueError("Заполните значение фильтра.")
        return key, value

    def dictionary_options(self, key):
        row = self._db.execute("SELECT payload FROM registry_dictionary WHERE key = %s", (key,)).fetchone()
        return row["payload"]["options"] if row else {}

    def configuration(self):
        with self._db.transaction():
            fields = self._db.execute("SELECT key, version, payload FROM registry_field ORDER BY key").fetchall()
            dictionaries = self._db.execute("SELECT key, version, payload FROM registry_dictionary ORDER BY key").fetchall()
        return {name: [{**row["payload"], "key": row["key"], "version": row["version"]} for row in rows]
                for name, rows in (("fields", fields), ("dictionaries", dictionaries))}

    def save_configuration(self, payload, *, dictionary=False):
        key = _config_key(payload["key"])
        definition = {"label": _clean_text(payload["label"], "название", 120, required=True)}
        table = "registry_dictionary" if dictionary else "registry_field"
        with write_transaction(self._db):
            current = self._db.execute(f"SELECT version, payload FROM {table} WHERE key = %s", (key,)).fetchone()
            version = current["version"] if current else 0
            if type(payload.get("expected_version")) is not int or payload["expected_version"] != version:
                raise OfficeConflict("Настройка уже изменилась. Обновите её перед сохранением.")
            previous = current["payload"] if current else {}
            if dictionary:
                values = payload["options"]
                if not isinstance(values, Mapping) or not 1 <= len(values) <= 100:
                    raise ValueError("Добавьте от 1 до 100 значений справочника.")
                definition["options"] = {_config_key(value): _clean_text(label, "значение", 120, required=True)
                                         for value, label in values.items()}
                if set(previous.get("options", {})) - definition["options"].keys():
                    raise ValueError("Ключи уже опубликованных значений справочника нужно сохранить.")
                if key == "resource_names" and definition["options"].keys() != _RESOURCE_NAMES.keys():
                    raise ValueError("Можно менять названия и порядок четырёх поддерживаемых ресурсов.")
                order = payload.get("option_order")
                if order is not None:
                    if (not isinstance(order, list) or not all(isinstance(item, str) for item in order)
                            or len(order) != len(definition["options"]) or set(order) != definition["options"].keys()):
                        raise ValueError("Порядок должен перечислять все коды справочника по одному разу.")
                    definition["option_order"] = order
                elif "option_order" in previous:
                    definition["option_order"] = [*previous["option_order"],
                                                  *(item for item in definition["options"] if item not in previous["options"])]
            else:
                kind = payload["type"]
                if not isinstance(kind, str) or kind not in _FIELD_TYPES:
                    raise ValueError("Выберите поддерживаемый тип поля.")
                definition["type"] = kind
                dictionaries = {row["key"]: row["payload"] for row in self._db.execute(
                    "SELECT key, payload FROM registry_dictionary"
                )}
                if kind == "dictionary":
                    source = _config_key(payload["dictionary"])
                    if source not in dictionaries:
                        raise ValueError("Выберите существующий справочник.")
                    definition["dictionary"] = source
                if current and (kind, definition.get("dictionary")) != (previous["type"], previous.get("dictionary")):
                    raise ValueError("Тип и справочник существующего поля изменить нельзя.")
                for flag in ("required", "archived"):
                    value = payload.get(flag, False)
                    if type(value) is not bool:
                        raise ValueError("Обязательность и архивирование задаются значениями да или нет.")
                    definition[flag] = value
                definition["default"] = _field_value(definition, payload.get("default"), dictionaries)
            if definition != previous:
                self._db.execute(
                    f"""INSERT INTO {table} (key, version, payload) VALUES (%s, %s, %s::jsonb)
                        ON CONFLICT (key) DO UPDATE SET version = EXCLUDED.version, payload = EXCLUDED.payload""",
                    (key, version + 1, _json(definition)),
                )
            return self.configuration()

    def _custom_fields(self, values, current):
        if not isinstance(values, Mapping):
            raise ValueError("Дополнительные поля должны быть объектом.")
        config = self.configuration()
        dictionaries = {row["key"]: row for row in config["dictionaries"]}
        fields = {row["key"]: row for row in config["fields"] if not row["archived"]}
        unknown = values.keys() - fields.keys()
        if unknown:
            raise ValueError("Неизвестные или архивные поля: " + ", ".join(sorted(unknown)))
        result = dict(current)
        for key, field in fields.items():
            value = _field_value(field, values.get(key, current.get(key, field["default"])), dictionaries)
            if value is None:
                if field["required"]:
                    raise ValueError(f"Заполните поле «{field['label']}».")
                result.pop(key, None)
            else:
                result[key] = value
        return result

    def get(self, office_id: str) -> dict:
        row = self._db.execute("SELECT * FROM registry_office WHERE id = %s", (office_id,)).fetchone()
        if row is None:
            raise OfficeNotFound("Отделение не найдено.")
        return _result(row)

    def photo_id(self, office_id):
        row = self._db.execute(
            "SELECT photo_id FROM registry_office_photo WHERE office_id = %s", (office_id,),
        ).fetchone()
        return row["photo_id"] if row else None

    def photo(self, office_id, photo_id):
        row = self._db.execute(
            "SELECT content FROM registry_office_photo WHERE office_id = %s AND photo_id = %s",
            (office_id, photo_id),
        ).fetchone()
        if row is None:
            raise OfficeNotFound("Фото отделения не найдено.")
        return bytes(row["content"])

    def set_photo(self, office_id, photo, expected_photo_id, actor):
        with write_transaction(self._db):
            row = self._db.execute(
                "SELECT status FROM registry_office WHERE id = %s FOR UPDATE", (office_id,),
            ).fetchone()
            if row is None or row["status"] == "archived":
                raise ValueError("Фото можно прикрепить к действующей карточке.")
            if self.photo_id(office_id) != expected_photo_id:
                raise OfficeConflict("Фото уже изменилось. Откройте актуальную карточку.")
            photo_id = uuid4().hex
            self._db.execute("""
                INSERT INTO registry_office_photo (office_id, photo_id, content, actor)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (office_id) DO UPDATE SET photo_id = excluded.photo_id,
                    content = excluded.content, actor = excluded.actor, updated_at = now()
            """, (office_id, photo_id, photo, actor))
            return photo_id

    def find_by_code(self, code: str) -> dict | None:
        row = self._db.execute("SELECT * FROM registry_office WHERE code_key = %s", (code.casefold(),)).fetchone()
        return _result(row) if row else None

    def create(self, payload: Mapping, actor: str, *, geography_source=None) -> dict:
        actor = _clean_text(actor, "actor", 120, required=True)
        if not isinstance(payload, Mapping):
            raise ValueError("Карточка отделения должна быть объектом.")
        data = _normalize({key: value for key, value in payload.items() if key not in ("id", "custom_fields")})
        office_id = _office_id(payload["id"]) if "id" in payload else (
            data["code"] if _ID.fullmatch(data["code"]) else uuid4().hex
        )
        try:
            with write_transaction(self._db):
                custom = self._custom_fields(payload.get("custom_fields", {}), {})
                if custom:
                    data["custom_fields"] = custom
                if geography_source is not None:
                    data["geography_source"] = geography_source
                self._insert(office_id, data, None, actor, _utc_now())
                return self.get(office_id)
        except IntegrityError as error:
            raise OfficeConflict("Отделение с таким кодом или идентификатором уже существует.") from error

    def update(self, office_id: str, payload: Mapping, expected_version: int, actor: str,
               *, geography_source=None) -> dict:
        actor = _clean_text(actor, "actor", 120, required=True)
        if type(expected_version) is not int or expected_version < 1:
            raise ValueError("Укажите положительную версию карточки.")
        if not isinstance(payload, Mapping):
            raise ValueError("Изменения карточки должны быть объектом.")
        try:
            with write_transaction(self._db):
                current = self.get(office_id)
                if current["version"] != expected_version:
                    raise OfficeConflict("Карточка уже изменилась. Откройте актуальную версию.")
                if current["status"] == "archived" and not (
                    set(payload) == {"status"} and payload["status"] in ("active", "temporarily_closed")
                ):
                    raise ValueError("Архивное отделение доступно только для просмотра. Восстановите его отдельной операцией.")
                before = {field: current.get(field, "") for field in _FIELDS}
                data = _normalize({**before, **{key: value for key, value in payload.items() if key != "custom_fields"}})
                previous = current.get("custom_fields", {})
                values = self._custom_fields(payload["custom_fields"], previous) if "custom_fields" in payload else previous
                if previous:
                    before["custom_fields"] = previous
                if values:
                    data["custom_fields"] = values
                old_source = current.get("geography_source")
                if old_source is not None:
                    before["geography_source"] = old_source
                if geography_source is None and all(
                    data[key] == before[key] for key in ("lat", "lon", "address_label", "region_id")
                ):
                    geography_source = old_source
                if geography_source is not None:
                    data["geography_source"] = geography_source
                if data == before:
                    return current
                version = expected_version + 1
                stamp = _utc_now()
                encoded = _json(data)
                self._db.execute(
                    """UPDATE registry_office
                       SET code_key = %s, region_id = %s, kind = %s, status = %s,
                           search_text = %s, version = %s, payload = %s
                       WHERE id = %s""",
                    (data["code"].casefold(), data["region_id"], data["type"], data["status"],
                     self._search_text(data), version, encoded, office_id),
                )
                self._db.execute(
                    "INSERT INTO registry_revision VALUES (%s, %s, %s, %s, %s)",
                    (office_id, version, actor, stamp, encoded),
                )
                return self.get(office_id)
        except IntegrityError as error:
            raise OfficeConflict("Отделение с таким кодом уже существует.") from error

    def history(self, office_id: str) -> list[dict]:
        office = self.get(office_id)
        rows = self._db.execute(
            """SELECT * FROM registry_revision WHERE office_id = %s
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
