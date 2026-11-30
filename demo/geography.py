"""Preview and apply an attributed batch of working office coordinates."""

from collections import Counter
import csv
from datetime import date
from hashlib import sha256
import hmac
from io import StringIO
import json
from pathlib import Path
import re
from secrets import token_bytes
from urllib.parse import urlsplit

from demo.office_registry import OfficeConflict, _normalize

_COLUMNS = ("code", "name", "region_id", "address_label", "lat", "lon", "timezone", "type")
MAX_CSV = 256 * 1024
MAX_ROWS = 1000
PILOT_PATH = Path(__file__).resolve().parents[1] / "dataset" / "geography" / "veliky-novgorod.csv"


def _address_key(address):
    return re.sub(r"\s*,\s*", ",", " ".join(address.casefold().replace("ё", "е").split()))


def known_coordinates(address, region_id):
    """Resolve an exact address using the attributed local pilot snapshot."""
    if not isinstance(address, str) or not address.strip() or len(address) > 360:
        return None
    address_key = _address_key(address)
    if not PILOT_PATH.is_file():
        return None
    with PILOT_PATH.open(encoding="utf-8-sig", newline="") as source:
        matches = [row for row in csv.DictReader(source)
                   if row["region_id"] == region_id and _address_key(row["address_label"]) == address_key]
    if len(matches) != 1:
        return None
    return {"lat": matches[0]["lat"], "lon": matches[0]["lon"], "source": {
        "label": "OpenStreetMap · Великий Новгород",
        "url": "https://www.openstreetmap.org/copyright",
        "as_of": "2026-11-30",
    }}


def _source(value):
    if not isinstance(value, dict) or value.keys() != {"label", "url", "as_of"}:
        raise ValueError("Укажите название, HTTPS-ссылку и дату источника координат.")
    limits = {"label": 120, "url": 500, "as_of": 10}
    normalized = {}
    for key, limit in limits.items():
        item = value[key]
        if (not isinstance(item, str) or not 1 <= len(item.strip()) <= limit
                or any(ord(char) < 32 or ord(char) == 127 for char in item)):
            raise ValueError("Проверьте название, ссылку и дату источника координат.")
        normalized[key] = item.strip()
    link = urlsplit(normalized["url"])
    if (link.scheme != "https" or not link.hostname or link.username is not None
            or any(char.isspace() or char == "\\" for char in normalized["url"])):
        raise ValueError("Источник координат должен иметь HTTPS-ссылку без учётных данных.")
    _ = link.port
    try:
        snapshot = date.fromisoformat(normalized["as_of"])
        if snapshot.isoformat() != normalized["as_of"]:
            raise ValueError
    except ValueError:
        raise ValueError("Укажите дату источника в формате ГГГГ-ММ-ДД.") from None
    return normalized


def _rows(text):
    if not isinstance(text, str) or not text or len(text.encode("utf-8")) > MAX_CSV:
        raise ValueError("Нужен непустой CSV размером не более 256 КиБ.")
    reader = csv.reader(StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    if tuple(next(reader, ())) != _COLUMNS:
        raise ValueError("Заголовок CSV должен содержать: " + ",".join(_COLUMNS))
    rows = []
    for values in reader:
        if not values:
            continue
        if len(rows) == MAX_ROWS:
            raise ValueError("В одной партии допускается до 1000 строк.")
        rows.append((reader.line_num, values))
    if not rows:
        raise ValueError("В CSV нет строк с отделениями.")
    return rows


def _propose(registry, rows, source):
    codes = Counter(values[0].strip().casefold() for _, values in rows
                    if len(values) == len(_COLUMNS) and values[0].strip())
    proposals = []
    for line, values in rows:
        raw = dict(zip(_COLUMNS, values))
        public = {
            "line": line, "code": raw.get("code", "").strip(), "name": raw.get("name", "").strip(),
            "region_id": raw.get("region_id", "").strip(), "lat": None, "lon": None, "issue": None,
        }
        current = None
        data = None
        try:
            if len(values) != len(_COLUMNS):
                raise ValueError("Число столбцов отличается от заголовка.")
            if any(ord(char) < 32 or ord(char) == 127 for value in values for char in value):
                raise ValueError("В ячейках недопустимы управляющие символы.")
            data = _normalize(raw)
            if data["lat"] is None:
                raise ValueError("Укажите широту и долготу.")
            coords = {field: data[field] for field in ("lat", "lon")}
            public.update({field: float(value) for field, value in coords.items()})
            key = data["code"].casefold()
            if codes[key] > 1:
                raise ValueError("Код отделения повторяется в файле.")
            current = registry.find_by_code(data["code"])
            if current:
                if current["dataset_id"] is not None or current["status"] == "archived":
                    raise ValueError("Код принадлежит синтетической или архивной карточке.")
                if current["region_id"] != data["region_id"]:
                    raise ValueError("Регион не совпадает с карточкой реестра.")
                public.update(code=current["code"], name=current["name"])
                same = all(current[field] == value for field, value in coords.items())
                action = "unchanged" if same and current.get("geography_source") == source else "update"
            else:
                action = "create"
        except ValueError as error:
            action = "blocked"
            public["issue"] = str(error)
        public["action"] = action
        proposals.append((public, current, data))
    return proposals


class GeographyImport:
    def __init__(self, registry):
        self.registry = registry
        self._key = token_bytes(32)

    def _response(self, proposals, source, actor):
        counts = {action: 0 for action in ("create", "update", "unchanged", "blocked")}
        rows = []
        for public, _, _ in proposals:
            rows.append(public)
            counts[public["action"]] += 1
        token = None
        if not counts["blocked"]:
            changes = [(public["action"], current and (current["id"], current["version"]), data)
                       for public, current, data in proposals]
            canonical = json.dumps([actor, source, changes], sort_keys=True, ensure_ascii=False).encode()
            token = hmac.new(self._key, canonical, sha256).hexdigest()
        return {"rows": rows, "counts": counts, "token": token}

    def run(self, payload, actor, *, confirm=False):
        rows = _rows(payload.get("csv"))
        source = _source(payload.get("source"))
        if not confirm:
            return self._response(_propose(self.registry, rows, source), source, actor)

        token = payload.get("token")
        if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{64}", token):
            raise ValueError("Сначала получите план импорта.")
        with self.registry.transaction():
            proposals = _propose(self.registry, rows, source)
            response = self._response(proposals, source, actor)
            if response["token"] is None or not hmac.compare_digest(token, response["token"]):
                raise OfficeConflict("План импорта устарел или содержит ошибки. Повторите проверку CSV.")
            for public, current, data in proposals:
                if public["action"] == "create":
                    self.registry.create(data, actor, geography_source=source)
                elif public["action"] == "update":
                    coords = {field: data[field] for field in ("lat", "lon")}
                    self.registry.update(current["id"], coords, current["version"], actor, geography_source=source)
            response["token"] = None
            return response
