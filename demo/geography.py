"""Preview and apply an attributed batch of working office coordinates."""

from collections import Counter
import base64
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import hmac
from io import StringIO
import json
import os
from pathlib import Path
import re
from secrets import token_bytes
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from demo.office_registry import OfficeConflict, _normalize

_COLUMNS = ("code", "name", "region_id", "address_label", "lat", "lon", "timezone", "type")
MAX_CSV = 512 * 1024
MAX_ROWS = 1200
PILOT_PATH = Path(__file__).resolve().parents[1] / "dataset" / "geography" / "veliky-novgorod.csv"
PILOT_SOURCE = {"label": "OpenStreetMap · Великий Новгород", "url": "https://www.openstreetmap.org/copyright",
                "as_of": "2026-11-30"}
ADDITIONAL_PATH = PILOT_PATH.with_name("veliky-novgorod-additional.csv")
ADDITIONAL_SOURCE = {**PILOT_SOURCE, "as_of": "2026-12-01"}
NOVGOROD_SNAPSHOTS = {
    "veliky-novgorod": (PILOT_PATH, PILOT_SOURCE),
    "veliky-novgorod-additional": (ADDITIONAL_PATH, ADDITIONAL_SOURCE),
}


def _address_key(address):
    return re.sub(r"\s*,\s*", ",", " ".join(address.casefold().replace("ё", "е").split()))


def known_coordinates(address, region_id):
    """Resolve an exact address using the attributed local snapshots."""
    if not isinstance(address, str) or not address.strip() or len(address) > 360:
        return None
    address_key = _address_key(address)
    matches = []
    for path, provenance in NOVGOROD_SNAPSHOTS.values():
        if not path.is_file():
            continue
        with path.open(encoding="utf-8-sig", newline="") as source:
            matches.extend({"lat": row["lat"], "lon": row["lon"], "source": provenance.copy()}
                           for row in csv.DictReader(source)
                           if row["region_id"] == region_id and _address_key(row["address_label"]) == address_key)
    if len(matches) != 1:
        return None
    return matches[0]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def address_candidates(address, region_name):
    """Query the operator-configured Nominatim instance on explicit request."""
    endpoint = os.environ.get("PEI_NOMINATIM_URL", "").strip().rstrip("/")
    if not endpoint:
        return None
    target = urlsplit(endpoint)
    if (target.scheme not in {"http", "https"} or not target.hostname or target.username is not None
            or target.query or target.fragment or any(char.isspace() or char == "\\" for char in endpoint)):
        raise ValueError("Проверьте адрес геокодера на сервере.")
    if not isinstance(address, str) or not 5 <= len(address.strip()) <= 360:
        raise ValueError("Укажите населённый пункт, улицу и номер дома.")
    query = urlencode({"q": ", ".join(filter(None, (address.strip(), region_name))), "format": "jsonv2",
                       "addressdetails": 1, "countrycodes": "ru", "accept-language": "ru", "limit": 5})
    request = Request(f"{endpoint}/search?{query}", headers={"User-Agent": "PostEnergyIntelligence/1.0"})
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=4) as response:
            data = json.loads(response.read(65537))
    except (OSError, ValueError) as error:
        raise ValueError("Служба поиска адресов временно недоступна.") from error
    if not isinstance(data, list):
        raise ValueError("Служба поиска вернула неожиданный ответ.")
    candidates = []
    for row in data[:5]:
        if not isinstance(row, dict) or not isinstance(row.get("address"), dict) or not row["address"].get("house_number"):
            continue
        label = row.get("display_name")
        if not isinstance(label, str) or not label.strip():
            continue
        try:
            lat, lon = (Decimal(str(row.get(axis))) for axis in ("lat", "lon"))
            if not all(value.is_finite() for value in (lat, lon)) or abs(lat) > 90 or abs(lon) > 180:
                continue
        except InvalidOperation:
            continue
        candidates.append({"lat": str(lat), "lon": str(lon), "label": label[:500], "source": {
            "label": "OpenStreetMap · Nominatim", "url": "https://www.openstreetmap.org/copyright",
            "as_of": date.today().isoformat(),
        }})
    return candidates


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
        raise ValueError("Нужен непустой CSV размером не более 512 КиБ.")
    reader = csv.reader(StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    if tuple(next(reader, ())) != _COLUMNS:
        raise ValueError("Заголовок CSV должен содержать: " + ",".join(_COLUMNS))
    rows = []
    for values in reader:
        if not values:
            continue
        if len(rows) == MAX_ROWS:
            raise ValueError("В одной партии допускается до 1200 строк.")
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

    def seed_demo(self):
        """Load the bundled real locations without overwriting existing cards."""
        with self.registry.transaction():
            for path, source in NOVGOROD_SNAPSHOTS.values():
                rows = _rows(path.read_text(encoding="utf-8-sig"))
                for public, _, data in _propose(self.registry, rows, source):
                    if public["action"] == "create":
                        self.registry.create(data, "seed:novgorod-geography", geography_source=source)

    def address_token(self, address, region_id, candidate, actor):
        data = json.dumps([_address_key(address), region_id, actor, candidate], ensure_ascii=False).encode()
        return base64.urlsafe_b64encode(data).decode() + "." + hmac.new(self._key, data, sha256).hexdigest()

    def resolve_address_token(self, token, address, region_id, actor):
        error = "Результат поиска адреса устарел. Повторите поиск или введите координаты вручную."
        if not isinstance(token, str) or len(token) > 6000 or not isinstance(address, str):
            raise ValueError(error)
        try:
            body, signature = token.split(".", 1)
            data = base64.urlsafe_b64decode(body)
            expected = hmac.new(self._key, data, sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError(error)
            saved_address, saved_region, saved_actor, candidate = json.loads(data)
            if (saved_address, saved_region, saved_actor) != (_address_key(address), region_id, actor):
                raise ValueError(error)
        except (ValueError, TypeError):
            raise ValueError(error) from None
        return candidate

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
        return {"rows": rows, "counts": counts, "token": token, "source": source}

    def run(self, payload, actor, *, confirm=False):
        if "pilot" in payload:
            pilot = payload["pilot"]
            if not isinstance(pilot, str) or pilot not in NOVGOROD_SNAPSHOTS or {"csv", "source"} & payload.keys():
                raise ValueError("Выберите набор ОПС Великого Новгорода или загрузите свой CSV с источником.")
            path, source = NOVGOROD_SNAPSHOTS[pilot]
            rows = _rows(path.read_text(encoding="utf-8-sig"))
            source = source.copy()
        else:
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
