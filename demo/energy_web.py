"""Serve the PEI browser demo directly or behind Caddy."""

import argparse
import base64
import binascii
import csv
import json
import os
from collections import OrderedDict
from contextlib import ExitStack
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import segno

from backend.analytics.archive import DemoArchive
from backend.analytics.anomalies import AnomalyPolicy, analyze_anomalies
from backend.database import Database, DatabaseError, IntegrityError, write_transaction
from backend.resources.file_import import normalize_readings_file
from backend.resources.file_export import write_charge_xlsx
from backend.resources.service import write_charge_csv
from backend.resources.repository import ResourceStore, utc_text
from backend.savings.portfolio import plan_portfolio
from backend.savings.recommendations import recommend_daily
from backend.simulation.navigation import compare_routes
from demo import meter_ocr, office_energy, receipt_ocr
from demo.access import AccountConflict, AuthStore, InvalidCredentials
from demo.automation import AutomationRules
from demo.energy_workflow import _encode
from demo.import_history import ImportHistory
from demo.incidents import IncidentService
from demo.infrastructure_map import InfrastructureMap
from demo.navigation import reference_case
from demo.navigation_archive import ARCHIVE_OFFICES, build_archive_case
from demo.office_registry import OfficeConflict, OfficeRegistry
from demo.operations import SCHEDULED, TRANSITIONS, OperationsStore, WorkConflict
from demo.receipt_comparison import ReceiptComparisons, ReceiptConflict
from demo.savings_portfolio_data import portfolio_candidates, portfolio_evidence
from demo.savings_verification import SavingsVerification
from demo.simulation_closure import compare_closure
from demo.simulation_crisis import compare_crisis
from demo.simulation_history import SimulationHistory
from demo.simulation_lab import compare_aging, compare_crews
from demo.simulation_modernization import compare_modernization
from demo.simulation_monte_carlo import compare_recovery
from demo.simulation_office import OfficeSimulation, ReplayUnavailable, replay_office_run
from demo.work_evidence import completion_checklist, prepare_completion
from demo.workflow_bridge import archive_rows
from demo.workflow_hourly import prepare_hourly, report_hourly, run_hourly
from demo.workflow_monthly import prepare_monthly, report_monthly, run_monthly


MAX_FILE = 6 * 1024 * 1024
MAX_BODY = MAX_FILE * 4 // 3 + 4096
MAX_PREVIEWS = 12
STATIC_ROOT = Path(__file__).resolve().with_name("web_static")
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/openapi.yaml": ("openapi.yaml", "application/yaml; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/registry": ("registry.html", "text/html; charset=utf-8"),
    "/registry.css": ("registry.css", "text/css; charset=utf-8"),
    "/office-energy": ("office-energy.html", "text/html; charset=utf-8"),
    "/office-energy.js": ("office-energy.js", "text/javascript; charset=utf-8"),
    "/passport": ("passport.html", "text/html; charset=utf-8"),
    "/passport.js": ("passport.js", "text/javascript; charset=utf-8"),
    "/anomalies": ("anomalies.html", "text/html; charset=utf-8"),
    "/anomalies.js": ("anomalies.js", "text/javascript; charset=utf-8"),
    "/automation": ("automation.html", "text/html; charset=utf-8"),
    "/automation.js": ("automation.js", "text/javascript; charset=utf-8"),
    "/registry.js": ("registry.js", "text/javascript; charset=utf-8"),
    "/operations": ("operations.html", "text/html; charset=utf-8"),
    "/operations.css": ("operations.css", "text/css; charset=utf-8"),
    "/operations.js": ("operations.js", "text/javascript; charset=utf-8"),
    "/navigation": ("navigation.html", "text/html; charset=utf-8"),
    "/navigation.js": ("navigation.js", "text/javascript; charset=utf-8"),
    "/incidents": ("incidents.html", "text/html; charset=utf-8"),
    "/incidents.js": ("incidents.js", "text/javascript; charset=utf-8"),
    "/infrastructure-map": ("infrastructure-map.html", "text/html; charset=utf-8"),
    "/infrastructure-map.css": ("infrastructure-map.css", "text/css; charset=utf-8"),
    "/infrastructure-map.js": ("infrastructure-map.js", "text/javascript; charset=utf-8"),
    "/savings-portfolio": ("savings-portfolio.html", "text/html; charset=utf-8"),
    "/savings-portfolio.js": ("savings-portfolio.js", "text/javascript; charset=utf-8"),
    "/simulation": ("simulation.html", "text/html; charset=utf-8"),
    "/simulation/closure": ("simulation-closure.html", "text/html; charset=utf-8"),
    "/simulation/crisis": ("simulation-crisis.html", "text/html; charset=utf-8"),
    "/simulation/history": ("simulation-history.html", "text/html; charset=utf-8"),
    "/simulation/modernization": ("simulation-modernization.html", "text/html; charset=utf-8"),
    "/simulation/monte-carlo": ("simulation-monte-carlo.html", "text/html; charset=utf-8"),
    "/simulation/office": ("simulation-office.html", "text/html; charset=utf-8"),
    "/simulation.js": ("simulation.js", "text/javascript; charset=utf-8"),
    "/simulation-closure.js": ("simulation-closure.js", "text/javascript; charset=utf-8"),
    "/simulation-crisis.js": ("simulation-crisis.js", "text/javascript; charset=utf-8"),
    "/simulation-history.js": ("simulation-history.js", "text/javascript; charset=utf-8"),
    "/simulation-modernization.js": ("simulation-modernization.js", "text/javascript; charset=utf-8"),
    "/simulation-monte-carlo.js": ("simulation-monte-carlo.js", "text/javascript; charset=utf-8"),
    "/simulation-office.js": ("simulation-office.js", "text/javascript; charset=utf-8"),
    "/scenario-form.js": ("scenario-form.js", "text/javascript; charset=utf-8"),
    "/login": ("login.html", "text/html; charset=utf-8"),
    "/login.js": ("login.js", "text/javascript; charset=utf-8"),
    "/session.js": ("session.js", "text/javascript; charset=utf-8"),
    "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
}
ACTOR = "demo-operator"
REQUEST_ACTOR = ContextVar("request_actor", default=None)
SESSION_COOKIE = "pei_demo_session"
PUBLIC_PATHS = {"/openapi.yaml", "/login", "/login.js", "/app.css", "/theme.js"}
COLUMNS = ("meter_id", "measured_at", "value", "unit", "interval_start")
MONTHLY_RESOURCES = {"electricity", "heat", "water", "gas"}
MAX_MANUAL_READINGS = 48


@dataclass
class Preview:
    store: ResourceStore
    office: object
    prepared: object
    mode: str
    uploaded: bool
    batch_id: str
    owner: str
    source: str
    receipt: dict | None = None
    report: dict | None = None


def _sample_csv(records):
    text = StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(COLUMNS)
    for meter_id, end, value, unit, start in records:
        writer.writerow((meter_id, utc_text(end), str(value), unit, utc_text(start) if start else ""))
    return text.getvalue()


def _upload_csv(upload, timezone_name):
    if not isinstance(upload, dict):
        raise ValueError("Файл передан в неверном формате.")
    suffix = Path(upload.get("name", "")).suffix.lower()
    if suffix not in (".csv", ".xlsx"):
        raise ValueError("Выберите файл CSV или XLSX.")
    try:
        raw = base64.b64decode(upload.get("content_base64", ""), validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("Файл не удалось прочитать.") from error
    if not raw or len(raw) > MAX_FILE:
        raise ValueError("Размер файла должен быть от 1 байта до 6 МБ.")
    with TemporaryDirectory(prefix="pei-upload-") as directory:
        path = Path(directory) / f"readings{suffix}"
        path.write_bytes(raw)
        with normalize_readings_file(path, timezone_name=timezone_name) as normalized:
            return normalized.read(), suffix[1:]


def _local_time(value, zone):
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is not None:
        return timestamp.astimezone(zone)
    matches = set()
    for fold in (0, 1):
        candidate = timestamp.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
        if candidate.astimezone(zone).replace(tzinfo=None) == timestamp:
            matches.add(candidate)
    if len(matches) != 1:
        raise ValueError("Местное время неоднозначно или отсутствует. Укажите смещение UTC.")
    return matches.pop().astimezone(zone)


def _manual_csv(entries, timezone_name):
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_MANUAL_READINGS:
        raise ValueError("В одной ручной партии должно быть от 1 до 48 показаний.")
    zone = ZoneInfo(timezone_name)
    text = StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow((*COLUMNS, "format_error", "raw_measured_at", "raw_value", "raw_unit"))
    for entry in entries:
        readings = entry if isinstance(entry, dict) else {}
        meter, measured_at, value, unit = (
            readings.get(key) for key in ("meter_id", "measured_at", "value", "unit")
        )
        try:
            if any(not isinstance(field, str) or not field.strip() or len(field) > 200
                   or any(char in field for char in "\r\n") for field in (meter, measured_at, value, unit)):
                raise ValueError("Заполните прибор, время, показание и единицу.")
            moment = utc_text(_local_time(measured_at.strip(), zone))
            normalized_value = Decimal(value.strip().replace(",", "."))
            if not normalized_value.is_finite():
                raise ValueError("Показание должно быть конечным числом.")
        except (TypeError, ValueError, DecimalException) as error:
            message = "Проверьте числовое показание." if isinstance(error, DecimalException) else str(error)
            writer.writerow(("", "", "", "", "", message, "", "", ""))
        else:
            writer.writerow((meter, moment, str(normalized_value), unit, "", "", measured_at, value, unit))
    return text.getvalue()


def _registry_card(row):
    return {**row, "kind": row["type"]}


def _registry_csv_text(value):
    # Quoting a field does not prevent a spreadsheet from executing a formula.
    if isinstance(value, str) and (value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(
        ("=", "+", "-", "@", "＝", "＋", "－", "＠")
    )):
        return "'" + value
    return value


def _registry_payload(payload):
    data = dict(payload)
    kind = data.pop("kind", None)
    if kind is not None:
        if "type" in data and data["type"] != kind:
            raise ValueError("Укажите один тип отделения.")
        data["type"] = kind
    return data


class WebDemo:
    def __init__(self, archive, database=None, *, demo_users=False):
        self.archive = archive
        self.office_simulation = OfficeSimulation(archive)
        self.infrastructure_map = InfrastructureMap(archive)
        self.previews = OrderedDict()
        dataset_id = archive.manifest["dataset_id"]
        self.database = database if database is not None else Database().temporary()
        with ExitStack() as lifetime:
            if database is None:
                lifetime.callback(self.database.drop)
            with self.database.connect() as connection, write_transaction(connection):
                connection.execute("CREATE TABLE IF NOT EXISTS demo_dataset (singleton BOOLEAN PRIMARY KEY CHECK (singleton), dataset_id TEXT NOT NULL)")
                connection.execute("INSERT INTO demo_dataset VALUES (TRUE, %s) ON CONFLICT (singleton) DO NOTHING", (dataset_id,))
                stored = connection.execute("SELECT dataset_id FROM demo_dataset WHERE singleton").fetchone()
                if stored["dataset_id"] != dataset_id:
                    raise ValueError("Эта схема занята другим набором данных. Укажите отдельную схему PostgreSQL.")
                have_accounts = connection.execute("SELECT to_regclass('access_user') IS NOT NULL AS enabled").fetchone()["enabled"]
            self.auth = AuthStore(self.database) if demo_users or have_accounts else None
            if self.auth is not None:
                lifetime.callback(self.auth.close)
            self.registry = OfficeRegistry(self.database)
            lifetime.callback(self.registry.close)
            self.registry.seed(archive_rows(archive, "offices"), dataset_id)
            if demo_users:
                self.auth.seed_demo()
            self.import_history = ImportHistory(self.database)
            lifetime.callback(self.import_history.close)
            self.simulation_history = SimulationHistory(self.database, dataset_id)
            lifetime.callback(self.simulation_history.close)
            self.ledger = ResourceStore(self.database)
            lifetime.callback(self.ledger.close)
            self.receipts = ReceiptComparisons(self.ledger)
            self.operations = OperationsStore(self.database)
            lifetime.callback(self.operations.close)
            self.incidents = IncidentService(self)
            self.automation = AutomationRules(self)
            self.savings_verification = SavingsVerification(self.database)
            lifetime.callback(self.savings_verification.close)
            self._lifetime = lifetime.pop_all()

    def close(self):
        try:
            for preview in self.previews.values():
                preview.store.close()
        finally:
            self._lifetime.close()

    def check_ready(self):
        # Use a live repository connection so a database restart cannot mask lost sessions.
        self.operations.db.execute("SELECT 1")

    @staticmethod
    def _actor_name():
        actor = REQUEST_ACTOR.get()
        return actor.username if actor is not None else ACTOR

    @staticmethod
    def _require(action, office=None):
        actor = REQUEST_ACTOR.get()
        if actor is None:
            return
        permitted = action in actor.permissions if office is None else actor.can(
            action, office_id=office.get("id"), region_id=office.get("region_id"),
        )
        if not permitted:
            raise PermissionError("У вашей роли нет доступа к этому действию или отделению.")

    @classmethod
    def _scope_filters(cls, action):
        cls._require(action)
        actor = REQUEST_ACTOR.get()
        return {} if actor is None else {"scope_id": actor.office_id, "scope_region": actor.region_id}

    def session(self):
        actor = REQUEST_ACTOR.get()
        return {"enabled": self.auth is not None, "username": actor.username if actor else None,
                "role": actor.role if actor else None, "permissions": sorted(actor.permissions) if actor else []}

    def create_user(self, payload):
        self._require("access.manage")
        if self.auth is None:
            raise ValueError("В этом запуске вход не настроен.")
        office_id, region_id = payload.get("office_id"), payload.get("region_id")
        if office_id is not None:
            self.registry.get(office_id)
        if region_id is not None and not self.registry.count_offices(region_id=region_id, include_archived=True):
            raise ValueError("Неизвестный регион.")
        actor = self.auth.create_user(
            payload["username"], payload["password"], payload["role"], office_id=office_id, region_id=region_id,
        )
        return {"username": actor.username, "role": actor.role,
                "office_id": actor.office_id, "region_id": actor.region_id}

    @property
    def offices(self):
        scope = self._scope_filters("energy.read")
        rows = self.registry.list_offices(limit=500, **scope)
        return [{"id": row["id"], "name": row["name"], "region_id": self.archive.offices[row["id"]].region_id,
                 "timezone": self.archive.offices[row["id"]].timezone}
                for row in rows if row["id"] in self.archive.offices]

    def simulation_office_options(self):
        return {"offices": self.offices, "date_min": self.office_simulation.date_min,
                "date_max": self.office_simulation.date_max}

    def _require_simulation_office(self, office_id):
        if not isinstance(office_id, str) or office_id not in self.archive.offices:
            raise ValueError("Выберите отделение из списка.")
        office = self.registry.get(office_id)
        self._require("energy.read", office)
        if office["status"] == "archived":
            raise ValueError("Выберите отделение из списка.")

    def simulation_office_assets(self, query):
        office_id = query.get("office_id", [""])[0]
        self._require_simulation_office(office_id)
        return self.office_simulation.catalog(office_id, query.get("as_of", [""])[0])

    def simulate_office(self, payload):
        request = dict(payload)
        save = request.pop("save", False)
        if type(save) is not bool:
            raise ValueError("Параметр сохранения должен быть логическим значением.")
        self._require_simulation_office(request.get("office_id"))
        result = self.office_simulation.compare(request)
        if save:
            summary = self.simulation_history.save(result, owner=self._simulation_owner())
            return {**result, "history_run": summary}
        return result

    @staticmethod
    def _simulation_owner():
        actor = REQUEST_ACTOR.get()
        return f"user:{actor.username}" if actor is not None else "local-demo"

    def _simulation_history_scope(self):
        return {office["id"] for office in self.offices}

    def simulation_runs(self, query):
        offset = int(query.get("offset", ["0"])[0])
        if not 0 <= offset <= 2**31 - 1:
            raise ValueError("Неверная позиция в истории запусков.")
        page_size = 30
        runs = self.simulation_history.list_runs(self._simulation_owner(), self._simulation_history_scope(),
                                                 offset=offset, limit=page_size + 1)
        return {"runs": runs[:page_size], "next_offset": offset + page_size if len(runs) > page_size else None}

    def simulation_run(self, run_id):
        return self.simulation_history.get(run_id, owner=self._simulation_owner(),
                                           office_ids=self._simulation_history_scope())

    def repeat_simulation(self, payload):
        saved = self.simulation_run(payload["id"])
        result = replay_office_run(saved["result"])
        summary = self.simulation_history.save(result, owner=self._simulation_owner(), rerun_of=saved["run"]["id"])
        return {"run": summary, "result": result}

    def infrastructure_overview(self, query):
        ids = [office["id"] for office in self.offices]
        as_of = query.get("as_of", [None])[0]
        run_id = query.get("run_id", [""])[0]
        scenario = None
        if run_id:
            saved = self.simulation_run(run_id)
            office_id, as_of = saved["run"]["office_id"], saved["run"]["as_of"]
            metrics = saved["result"]["office_comparison"].get(office_id, {})
            scenario = {"id": run_id, "office_id": office_id, "as_of": as_of,
                        "expected_failures": metrics.get("expected_failures")}
        result = self.infrastructure_map.overview(ids, as_of)
        counts = self.incidents.open_counts(ids)
        regions = {row["id"]: row for row in result["regions"]}
        for row in regions.values():
            row["open_incidents"] = 0
        for office in result["offices"]:
            office["open_incidents"] = counts.get(office["id"], 0)
            regions[office["region_id"]]["open_incidents"] += office["open_incidents"]
        result["summary"]["open_incidents"] = sum(counts.values())
        result["scenario"] = scenario
        return result

    def infrastructure_overuse(self, query):
        resource = query.get("resource", ["electricity"])[0]
        if resource not in MONTHLY_RESOURCES or resource not in self.archive.resources:
            raise ValueError("Выберите один из четырёх ресурсов.")
        return self.infrastructure_map.overuse([office["id"] for office in self.offices], resource,
                                               query.get("as_of", [None])[0])

    def infrastructure_office(self, query):
        office_id = query.get("office_id", [""])[0]
        self._require_simulation_office(office_id)
        return self.infrastructure_map.office(office_id, query.get("as_of", [None])[0])

    def savings_portfolio_options(self):
        scope = {office["id"] for office in self.offices}
        return {"dataset_id": self.archive.manifest["dataset_id"], "candidates": portfolio_candidates(scope),
                "evidence": portfolio_evidence(self.archive, scope)}

    def savings_portfolio(self, payload):
        candidates = portfolio_candidates(office["id"] for office in self.offices)
        return {**plan_portfolio(candidates, payload), "dataset_id": self.archive.manifest["dataset_id"],
                "source": "illustrative-eco-03/1"}

    def _registry_filters(self, query):
        scope = self._scope_filters("registry.read")
        def first(field, default=""):
            return query.get(field, [default])[0]

        key, value = first("field"), first("value")
        if bool(key) != bool(value):
            raise ValueError("Укажите дополнительное поле и его значение.")
        return {
            "query": first("query"), "region_id": first("region_id") or None,
            "kind": first("kind") or None, "status": first("status") or None,
            "include_archived": first("include_archived") == "1",
            "custom": self.registry.custom_filter(key, value) if key else None,
            **scope,
        }

    def registry_list(self, query):
        filters = self._registry_filters(query)
        limit, offset = int(query.get("limit", ["20"])[0]), int(query.get("offset", ["0"])[0])
        list_rows = self.registry.list_offices(**filters, limit=limit, offset=offset)
        return {"offices": [_registry_card(row) for row in list_rows],
                "total": self.registry.count_offices(**filters)}

    def registry_export(self, query):
        filters = self._registry_filters(query)
        config = self.registry.configuration()
        fields = [field for field in config["fields"] if not field["archived"]]
        dictionaries = {row["key"]: row["options"] for row in config["dictionaries"]}
        columns = ("code", "name", "region_id", "type", "status", "address_label", "area_m2", "timezone")
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow((*columns, *(_registry_csv_text(f"{field['key']} · {field['label']}") for field in fields)))
        for office in self.registry.export_offices(**filters):
            custom = office.get("custom_fields", {})
            values = [_registry_csv_text(office[key]) for key in columns]
            for field in fields:
                value = custom.get(field["key"])
                if field["type"] == "dictionary" and value is not None:
                    value = dictionaries[field["dictionary"]].get(value, value)
                if type(value) is bool:
                    value = "true" if value else "false"
                values.append(value if field["type"] in ("number", "date", "boolean") else _registry_csv_text(value))
            writer.writerow(values)
        return output.getvalue().encode("utf-8-sig")

    def registry_configuration(self):
        self._require("registry.read")
        return self.registry.configuration()

    def save_registry_field(self, payload):
        self._require("registry.configure")
        return self.registry.save_configuration(payload)

    def save_registry_dictionary(self, payload):
        self._require("registry.configure")
        return self.registry.save_configuration(payload, dictionary=True)

    def office_card(self, office_id):
        office = self.registry.get(office_id)
        self._require("registry.read", office)
        return {"office": _registry_card(office), "history": self.registry.history(office_id)}

    def office_passport(self, office_id):
        office = self.registry.get(office_id)
        self._require("registry.read", office)
        self._require("operations.read", office)
        items = self.operations.list_work(office_id=office_id)
        active = sorted((item for item in items if item["status"] in SCHEDULED), key=lambda item: item["due_at"])
        fields = ("id", "code", "name", "address_label", "status", "schedule", "timezone", "responsible_role")
        return {"office": {key: office[key] for key in fields},
                "open_work_count": len(active),
                "works": [{key: item[key] for key in ("id", "title", "status", "due_at", "planned_day")}
                          for item in active[:10]]}

    def create_office(self, payload):
        self._require("registry.create", payload)
        row = self.registry.create(_registry_payload(payload), self._actor_name())
        return self.office_card(row["id"])

    def update_office(self, payload):
        office = self.registry.get(payload["id"])
        changes = _registry_payload(payload["changes"])
        self._require("registry.update", office)
        if changes.get("region_id", office["region_id"]) != office["region_id"]:
            self._require("registry.relocate", office)
        if changes.get("status", office["status"]) != office["status"] and (
            changes.get("status") == "archived" or office["status"] == "archived"
        ):
            self._require("registry.archive", office)
        row = self.registry.update(office["id"], changes, payload["expected_version"], self._actor_name())
        return self.office_card(row["id"])

    def office_ledger(self, payload, command="status"):
        office_id = payload["office_id"]
        if not isinstance(office_id, str) or not office_id:
            raise ValueError("Выберите отделение в реестре.")
        office = self.registry.get(office_id)
        self._require("energy.read", office)
        if office_id in self.archive.offices or office["status"] == "archived":
            raise ValueError("Постоянный учёт доступен для новых отделений вне архива.")

        actor = REQUEST_ACTOR.get()
        scope = {"office_id": office_id, "region_id": office["region_id"]}
        manager = actor is None or actor.can("energy.ledger.write", **scope)
        can_configure = actor is None or actor.can("registry.update", **scope)
        if command in ("configure", "replace", "tariff"):
            self._require("registry.update", office)
            handler = {"configure": office_energy.configure, "replace": office_energy.replace_meter,
                       "tariff": office_energy.change_tariff}[command]
            handler(self.ledger, office, payload)
        elif command == "ocr":
            if not manager:
                self._require("energy.import", office)
            meter_id = payload.get("meter_id")
            if not any(entry.meter.id == meter_id for entry in self.ledger.meters(office_id)):
                raise ValueError("Выберите счётчик этого отделения.")
            return {"candidates": meter_ocr.recognize(payload.get("content_base64"))}
        elif command == "receipt-ocr":
            if not manager:
                self._require("energy.import", office)
            return receipt_ocr.recognize(payload.get("content_base64"))
        elif command == "receipt-compare":
            if not manager:
                self._require("energy.approve", office)
            return {"receipt": self.receipts.save(office, payload, self._actor_name())}
        elif command == "receipt-history":
            return {"receipts": self.receipts.list_for_office(office_id)}
        elif command == "preview":
            if ("readings" in payload) == ("file" in payload):
                raise ValueError("Передайте показания вручную или загрузите один файл.")
            if not manager:
                self._require("energy.import", office)
            if "readings" in payload:
                content, origin = _manual_csv(payload["readings"], office["timezone"]), "manual"
            else:
                content, origin = _upload_csv(payload["file"], office["timezone"])
            batch, preview = self.ledger.stage_import(content, office_id=office_id, actor=self._actor_name(), origin=origin)
            can_confirm = preview["status"] == "preview" and preview["candidates"] > 0 and not any(
                issue["severity"] == "error" for issue in preview["issues"]
            )
            return {**preview, "batch_id": batch, "can_confirm": can_confirm,
                    "rows": preview["rows"][:30], "issues": preview["issues"][:100]}
        elif command == "confirm":
            if not manager:
                self._require("energy.approve", office)
            batch_id = payload["batch_id"]
            if not isinstance(batch_id, str) or len(batch_id) != 64:
                raise ValueError("Неверный идентификатор партии.")
            receipt = self.ledger.confirm_import(batch_id, actor=self._actor_name(), office_id=office_id)
            return {**receipt, "issues": receipt["issues"][:100], "rows": receipt["rows"][:30]}
        elif command == "calculate":
            return office_energy.calculate(self.ledger, office, payload)

        return {"name": office["name"], "timezone": office["timezone"],
                "meters": [{"id": entry.meter.id, "serial": entry.serial, "resource": entry.meter.resource,
                            "unit": entry.meter.unit, "installed_at": entry.meter.installed_at,
                            "removed_at": entry.meter.removed_at} for entry in self.ledger.meters(office_id)],
                "tariffs": [{"resource": tariff.resource, "unit": tariff.unit, "start": tariff.start,
                             "end": tariff.end, "rate": tariff.rate, "version": tariff.version}
                            for tariff in office_energy.office_tariffs(self.ledger, office_id)],
                "can_configure": can_configure,
                "can_import": manager or "energy.import" in actor.permissions,
                "can_approve": manager or "energy.approve" in actor.permissions}

    def saved_imports(self, office_id):
        self._require("energy.read", self.registry.get(office_id))
        return {"office_id": office_id, "imports": self.import_history.list(office_id)}

    def saved_import(self, token):
        result = self.import_history.get(token)
        self._require("energy.read", self.registry.get(result["office_id"]))
        return result

    def export_import(self, token, format_name):
        saved = self.saved_import(token)
        report = saved["report"]
        if report["mode"] == "monthly":
            entry = report["current"]
            dates = entry or {}
            resource, unit = report["resource"], report["unit"]
        else:
            entry = report["accounting"]
            dates = report["period"]
            resource, unit = entry["resource"], entry["unit"]
        if entry is None:
            raise LookupError("Для этой партии нет расчёта выбранного периода.")
        calculation = {
            "id": entry["calculation_id"], "office_id": report["office_id"], "start": dates["start"],
            "end": dates["end_exclusive"], "currency": "RUB",
            "resources": [{
                "resource": resource, "unit": unit, "quantity": entry["quantity"],
                "variable_charge_rub": entry["variable_charge_rub"], "issues": entry["issues"],
                "estimated": bool(entry.get("estimated_allocation_present")),
            }],
        }
        if format_name == "csv":
            output = StringIO(newline="")
            write_charge_csv(calculation, output)
            return output.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8"
        if format_name == "xlsx":
            with TemporaryDirectory(prefix="pei-export-") as directory:
                target = Path(directory) / "report.xlsx"
                write_charge_xlsx(calculation, target)
                return target.read_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        raise LookupError("Формат выгрузки недоступен.")

    def operations_offices(self):
        offices = []
        offset = 0
        filters = self._scope_filters("operations.read")
        while rows := self.registry.list_offices(limit=100, offset=offset, **filters):
            offices.extend({key: row[key] for key in ("id", "name", "region_id", "timezone")} for row in rows)
            offset += len(rows)
        return {"dataset_id": self.archive.manifest["dataset_id"], "offices": offices}

    def navigation_options(self):
        scope_ids = {office["id"] for office in self.operations_offices()["offices"]}
        return {"archive_available": ARCHIVE_OFFICES <= scope_ids and ARCHIVE_OFFICES <= self.archive.offices.keys()}

    def navigation_compare(self, payload):
        self._require("operations.read")
        case = payload.get("case")
        if case == "reference":
            return compare_routes(reference_case(payload))
        if case == "incidents":
            return self.incidents.compare_routes(payload)
        if case == "archive":
            if not self.navigation_options()["archive_available"]:
                raise PermissionError("Архивный маршрут доступен при наличии доступа ко всем ОПС набора.")
            return compare_routes(build_archive_case(self.archive))
        raise ValueError("Выберите эталонный или архивный набор.")

    def _work_office(self, office_id, *, writing=False, action="operations.read"):
        office = self.registry.get(office_id)
        self._require(action, office)
        if writing and office["status"] == "archived":
            raise ValueError("Работы в архивном отделении доступны только для просмотра.")
        return office

    @staticmethod
    def _work_range(values):
        start, end = date.fromisoformat(values["start"]), date.fromisoformat(values["end"])
        if not 0 < (end - start).days <= 366:
            raise ValueError("Выберите календарный период до 366 дней.")
        return start, end

    def work_list(self, query):
        values = {key: items[0] for key, items in query.items()}
        office = self._work_office(values["office_id"])
        start, end = self._work_range(values)
        now = datetime.now(timezone.utc)
        rows = self.operations.list_work(
            office_id=office["id"], start=start, end=end, status=values.get("status") or None, as_of=now,
        )
        return {"works": [self._work_rights(row, office) for row in rows], "as_of": now, "timezone": office["timezone"]}

    def work_notifications(self, office_id, *, read_id=None):
        if not isinstance(office_id, str):
            raise ValueError("Выберите отделение.")
        office = self._work_office(office_id)
        if office["status"] == "archived":
            if read_id is not None:
                raise WorkNotFound("Уведомление недоступно.")
            return {"notifications": []}
        actor = REQUEST_ACTOR.get()
        can_assign = actor is None or actor.can("operations.assign", office_id=office_id, region_id=office["region_id"])
        rows = self.operations.notifications(office_id, self._actor_name(), can_assign=can_assign,
                                             demo=actor is None, read_id=read_id)
        return {"notifications": rows} if read_id is None else {"read": True}

    def read_work_notification(self, payload):
        notice = payload["id"]
        if not isinstance(notice, str) or len(notice) != 36:
            raise ValueError("Неверный идентификатор уведомления.")
        return self.work_notifications(payload["office_id"], read_id=notice)

    @staticmethod
    def _may_read_completion(work):
        actor = REQUEST_ACTOR.get()
        return actor is None or actor.role != "employee" or work["assignee"] == actor.username

    def work_card(self, work_id):
        row = self.operations.get_work(work_id)
        office = self._work_office(row["office_id"])
        history = self.operations.history(work_id)
        if self._may_read_completion(row):
            reports = self.operations.completion_reports(work_id)
            for event in history:
                version = event["version"]
                if version in reports:
                    event["completion"] = {"checklist": reports[version],
                                           "photo_url": f"/api/operations/{work_id}/photo/{version}"}
        return {"work": self._work_rights(row, office), "history": history,
                "savings": self.savings_verification.get(work_id)}

    def complete_work(self, payload):
        work_id = payload["id"]
        if not isinstance(work_id, str) or not work_id:
            raise ValueError("Укажите идентификатор работы.")
        row = self.operations.get_work(work_id)
        self._work_office(row["office_id"], writing=True, action="operations.work")
        if not self._may_read_completion(row):
            raise PermissionError("Сотрудник может выполнять только назначенные ему работы.")
        checklist, note, photo = prepare_completion(payload)
        self.operations.complete_with_report(
            work_id, payload["expected_version"], self._actor_name(), checklist=checklist, note=note, photo=photo,
        )
        return self.work_card(work_id)

    def work_photo(self, work_id, version):
        work = self.operations.get_work(work_id)
        self._work_office(work["office_id"])
        if not self._may_read_completion(work):
            raise PermissionError("Фото доступно исполнителю и ответственным в области ОПС.")
        return self.operations.completion_photo(work_id, version)

    def work_savings(self, payload):
        row = self.operations.get_work(payload["id"])
        office = self._work_office(row["office_id"], writing=True, action="operations.verify")
        result = self.savings_verification.save(
            row, self.operations.history(row["id"]), office, payload, archive=self.archive,
            import_history=self.import_history, actor=self._actor_name(),
        )
        return {"savings": result}

    def create_work(self, payload):
        office = self._work_office(payload["office_id"], writing=True, action="operations.create")
        zone = ZoneInfo(office["timezone"])
        fields = {**payload, "planned_at": _local_time(payload["planned_at"], zone),
                  "due_at": _local_time(payload["due_at"], zone)}
        row = self.operations.create_work(fields, self._actor_name())
        return self.work_card(row["id"])

    @staticmethod
    def _transition_action(row, status):
        if status == "assigned":
            return "operations.assign"
        if status == "verified" or (status == "rejected" and row["status"] == "completed"):
            return "operations.verify"
        if status == "cancelled":
            return "operations.cancel"
        return "operations.work"

    def _work_rights(self, row, office):
        allowed = []
        actor = REQUEST_ACTOR.get()
        for status in sorted(TRANSITIONS[row["status"]]):
            action = self._transition_action(row, status)
            if office["status"] == "archived":
                continue
            if actor is not None and not actor.can(action, office_id=office["id"], region_id=office["region_id"]):
                continue
            if actor is not None and actor.role == "employee" and row["assignee"] != actor.username:
                continue
            allowed.append(status)
        result = {**row, "allowed_transitions": allowed}
        if "completed" in allowed:
            result["completion_checklist"] = completion_checklist()
        return result

    def transition_work(self, payload):
        work_id = payload["id"]
        row = self.operations.get_work(work_id)
        status = payload["status"]
        self._work_office(row["office_id"], writing=True, action=self._transition_action(row, status))
        actor = REQUEST_ACTOR.get()
        if actor is not None and actor.role == "employee" and row["assignee"] != actor.username:
            raise PermissionError("Сотрудник может выполнять только назначенные ему работы.")
        self.operations.transition(
            work_id, status, payload["expected_version"], self._actor_name(),
            assignee=payload.get("assignee"), note=payload.get("note"),
        )
        return self.work_card(work_id)

    def work_templates(self, query):
        office = self._work_office(query.get("office_id", [""])[0])
        return {"templates": self.operations.list_templates(office_id=office["id"], include_inactive=True)}

    def create_template(self, payload):
        office = self._work_office(payload["office_id"], writing=True, action="operations.template")
        template = self.operations.create_template({**payload, "timezone": office["timezone"]}, self._actor_name())
        return {"template": template}

    def update_template(self, payload):
        office = self._work_office(payload["office_id"], writing=True, action="operations.template")
        allowed = {template["id"] for template in self.operations.list_templates(office_id=office["id"], include_inactive=True)}
        if payload["id"] not in allowed:
            raise LookupError("Шаблон не найден в этом отделении.")
        changes = dict(payload["changes"])
        if "timezone" in changes:
            changes["timezone"] = office["timezone"]
        template = self.operations.update_template(
            payload["id"], changes, payload["expected_version"], self._actor_name(),
        )
        return {"template": template}

    def generate_work(self, payload):
        office = self._work_office(payload["office_id"], writing=True, action="operations.template")
        start, end = self._work_range(payload)
        created = self.operations.generate(start, end, self._actor_name(), office_id=office["id"])
        return {"created": created, "count": len(created)}

    def _selection(self, payload, action="energy.read"):
        mode = payload.get("mode")
        if mode not in ("monthly", "hourly"):
            raise ValueError("Выберите месячный или почасовой режим.")
        office_id = payload.get("office_id")
        if not isinstance(office_id, str) or office_id not in self.archive.offices or (
            self.registry.get(office_id)["status"] == "archived"
        ):
            raise ValueError("Выберите отделение из списка.")
        self._require(action, self.registry.get(office_id))
        office = self.archive.offices[office_id]
        start, end = (date.fromisoformat(payload[key]) for key in ("start", "end"))
        if not 0 < (end - start).days <= 366:
            raise ValueError("Выберите период положительной длительности до 366 дней.")
        options = {"start": start, "end": end}
        resource = payload.get("resource", "electricity")
        if not isinstance(resource, str) or resource not in MONTHLY_RESOURCES:
            raise ValueError("Выберите один из четырёх ресурсов.")
        if mode == "hourly" and resource != "electricity":
            raise ValueError("Почасовое демо доступно для электроэнергии.")
        if mode == "monthly":
            options.update(
                resource=resource,
                reference_start=date.fromisoformat(payload["reference_start"]),
                reference_end=date.fromisoformat(payload["reference_end"]),
                normalize_daily=payload.get("normalize_daily") is True,
            )
        return mode, office, options

    def demo(self, payload):
        mode, office, options = self._selection(payload)
        run = run_monthly if mode == "monthly" else run_hourly
        return run(self.archive, office, database=self.database, **options)

    def daily_diagnosis(self, payload):
        office_id = payload["office_id"]
        self._require_simulation_office(office_id)
        office = self.archive.offices[office_id]
        resource = payload.get("resource")
        if not isinstance(resource, str) or resource not in MONTHLY_RESOURCES:
            raise ValueError("Выберите один из четырёх ресурсов.")
        start, end = self._work_range(payload)
        if not self.archive.start <= start < end <= self.archive.end:
            raise ValueError("Даты должны находиться внутри архива.")
        if not self.archive.applicable(resource, [office]):
            return {"analysis": {"status": "not_applicable"}, "recommendations": []}
        policy = AnomalyPolicy()
        history = max(self.archive.start, start - timedelta(days=policy.max_history_days))
        result = analyze_anomalies(self.archive.daily(resource, [office], history, end), start, end, policy=policy)
        return {"analysis": result, "source": self.archive.evidence(),
                "recommendations": recommend_daily(result, dataset_id=self.archive.manifest["dataset_id"])}

    def reading_options(self, query):
        if any(len(values) != 1 for values in query.values()):
            raise ValueError("У каждого параметра должно быть одно значение.")
        payload = {key: values[0] for key, values in query.items()}
        payload["normalize_daily"] = payload.get("normalize_daily") == "true"
        mode, office, options = self._selection(payload, "energy.import")
        if mode != "monthly":
            raise ValueError("Ручной ввод доступен в месячном режиме.")
        store = ResourceStore(dsn=self.database.dsn)
        try:
            prepared = prepare_monthly(store, self.archive, office, **options)
        finally:
            store.close()
        meters = [{"id": entry.meter.id, "unit": entry.meter.unit,
                   "installed_at": utc_text(entry.meter.installed_at),
                   "removed_at": utc_text(entry.meter.removed_at) if entry.meter.removed_at else None}
                  for entry in prepared.meters]
        return {"meters": meters, "resource": options["resource"], "timezone": office.timezone}

    def preview(self, payload):
        mode, office, options = self._selection(payload, "energy.import")
        owner = self._actor_name()
        manual = "readings" in payload
        file = payload.get("file") is not None
        if manual and (file or mode != "monthly"):
            raise ValueError("Ввод вручную доступен для месячных показаний отдельной партией.")
        source = "manual" if manual else "file" if file else "archive"
        uploaded = source != "archive"
        store = ResourceStore(dsn=self.database.dsn)
        try:
            if mode == "monthly":
                prepared = prepare_monthly(store, self.archive, office, **options)
                if not prepared.meter_ids:
                    raise ValueError("Для выбранного ОПС и периода нет основного прибора учёта.")
            else:
                prepared = prepare_hourly(store, self.archive, office, **options, uploaded=uploaded)
            if manual:
                content, origin = _manual_csv(payload["readings"], office.timezone), "manual"
            elif file:
                content, origin = _upload_csv(payload["file"], office.timezone)
            else:
                content, origin = _sample_csv(prepared.records), "csv"
            batch, result = store.stage_import(content, office_id=office.id, actor=owner, origin=origin)
        except Exception:
            store.close()
            raise

        if len(self.previews) >= MAX_PREVIEWS:
            self.previews.popitem(last=False)[1].store.close()
        token = uuid4().hex
        self.previews[token] = Preview(store, office, prepared, mode, uploaded, batch, owner, source)
        result.update(
            token=token, source=source, meters=prepared.meter_ids,
            row_count=len(result["rows"]), issue_count=len(result["issues"]),
        )
        result["rows"] = result["rows"][:30]
        result["issues"] = result["issues"][:100]
        return result

    def sample(self, token):
        preview = self.previews.get(token)
        if preview is None or preview.uploaded:
            raise LookupError("Предпросмотр примера устарел. Откройте его снова.")
        self._require("energy.import", self.registry.get(preview.office.id))
        if preview.owner != self._actor_name():
            raise PermissionError("Предпросмотр создан другой учётной записью.")
        return _sample_csv(preview.prepared.records)

    def confirm(self, payload):
        token = payload.get("token")
        if not isinstance(token, str):
            raise LookupError("Предпросмотр устарел. Загрузите данные ещё раз.")
        if token not in self.previews:
            saved = self.saved_import(token)
            self._require("energy.approve", self.registry.get(saved["office_id"]))
            return {"receipt": {**saved["receipt"], "replayed": True}, "report": saved["report"]}
        preview = self.previews[token]
        self.previews.move_to_end(token)
        self._require("energy.approve", self.registry.get(preview.office.id))
        if preview.owner != self._actor_name():
            raise PermissionError("Предпросмотр создан другой учётной записью.")
        if preview.receipt is not None:
            return {"receipt": {**preview.receipt, "replayed": True}, "report": preview.report}
        if self.registry.get(preview.office.id)["status"] == "archived":
            raise ValueError("Нельзя подтвердить импорт для архивного отделения.")

        receipt = preview.store.confirm_import(
            preview.batch_id, actor=preview.owner, atomic=payload.get("partial") is not True,
        )
        if receipt["status"] == "blocked":
            return {"receipt": {"status": "blocked", "applied": 0, "issues": receipt["issues"][:100],
                                "replayed": False}, "report": None}

        metadata = {"batch_id": preview.batch_id, "applied_rows": receipt["applied"], "status": receipt["status"]}
        render = report_monthly if preview.mode == "monthly" else report_hourly
        report = render(
            preview.store, self.archive, preview.office, preview.prepared,
            imported=metadata, uploaded=preview.uploaded,
        )
        if preview.source == "manual":
            report["source"]["readings"] = "manual_cumulative_registers"
        summary = {key: receipt[key] for key in ("status", "applied", "issues")}
        self.import_history.save(token, preview.office.id, preview.mode, preview.source,
                                 preview.store, summary, report)
        preview.receipt, preview.report = summary, report
        return {"receipt": {**summary, "replayed": False}, "report": report}


class DemoHTTPServer(HTTPServer):
    def __init__(self, address, app, *, public_origin=None):
        self.app = app
        self.public_origin = public_origin
        self.secure_cookies = public_origin is not None and public_origin.startswith("https://")
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body, content_type, *, attachment=None, cookie=None, location=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        if attachment is not None:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        if location is not None:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, payload, *, cookie=None):
        data = json.dumps(payload, ensure_ascii=False, default=_encode, allow_nan=False).encode("utf-8")
        self._send(status, data, "application/json; charset=utf-8", cookie=cookie)

    def _local_request(self):
        host, origin = self.headers.get("Host"), self.headers.get("Origin")
        public_origin = self.server.public_origin
        if public_origin is not None:
            return host == urlsplit(public_origin).netloc and origin in (None, public_origin)
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            hosts.update(("127.0.0.1", "localhost"))
        return host in hosts and (origin is None or origin == f"http://{host}")

    def _cookie_token(self):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        return cookies[SESSION_COOKIE].value if SESSION_COOKIE in cookies else None

    def _set_cookie(self, value, age):
        secure = "; Secure" if self.server.secure_cookies else ""
        return f"{SESSION_COOKIE}={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict{secure}"

    def do_GET(self):
        if self.path == "/healthz" and (self.client_address[0] == "127.0.0.1" or self._local_request()):
            try:
                self.server.app.check_ready()
            except DatabaseError:
                self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"status": "unavailable"})
            else:
                self._json(HTTPStatus.OK, {"status": "ok"})
            return
        if not self._local_request():
            self._json(HTTPStatus.FORBIDDEN, {"error": "Используйте настроенный адрес сервера."})
            return
        url = urlsplit(self.path)
        path = url.path
        auth = self.server.app.auth
        try:
            actor = auth.lookup(self._cookie_token()) if auth is not None else None
        except DatabaseError:
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Хранилище PostgreSQL недоступно."})
            return
        query = parse_qs(url.query, keep_blank_values=True)
        if path == "/login" and (auth is None or actor is not None):
            passport = query.get("passport", [""])[0]
            location = "/passport?" + urlencode({"office_id": passport}) if passport else "/"
            self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", location=location)
            return
        if auth is not None and actor is None and path not in PUBLIC_PATHS | {"/api/session"}:
            if path in STATIC_FILES and STATIC_FILES[path][0].endswith(".html"):
                destination = "/login"
                if path == "/passport" and query.get("office_id"):
                    destination += "?" + urlencode({"passport": query["office_id"][0]})
                self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", location=destination)
            else:
                self._json(HTTPStatus.UNAUTHORIZED, {"error": "Войдите в учётную запись."})
            return
        context = REQUEST_ACTOR.set(actor)
        try:
            self._get(path, query)
        finally:
            REQUEST_ACTOR.reset(context)

    def _get(self, path, query):
        try:
            if path in STATIC_FILES:
                filename, content_type = STATIC_FILES[path]
                self._send(HTTPStatus.OK, (STATIC_ROOT / filename).read_bytes(), content_type)
            elif path == "/api/session":
                self._json(HTTPStatus.OK, self.server.app.session())
            elif path == "/api/office-passport":
                self._json(HTTPStatus.OK, self.server.app.office_passport(query["office_id"][0]))
            elif path == "/api/office-passport/qr":
                office_id = query["office_id"][0]
                office = self.server.app.registry.get(office_id)
                self.server.app._require("registry.read", office)
                origin = self.server.public_origin or "http://" + self.headers["Host"]
                target = origin.rstrip("/") + "/passport?" + urlencode({"office_id": office_id})
                image = BytesIO()
                segno.make_qr(target).save(image, kind="png", scale=7, light="white")
                self._send(HTTPStatus.OK, image.getvalue(), "image/png")
            elif path == "/api/offices":
                self._json(HTTPStatus.OK, {"dataset_id": self.server.app.archive.manifest["dataset_id"],
                                           "offices": self.server.app.offices})
            elif path == "/api/demo/simulation/office/options":
                self._json(HTTPStatus.OK, self.server.app.simulation_office_options())
            elif path == "/api/demo/simulation/office/assets":
                self._json(HTTPStatus.OK, self.server.app.simulation_office_assets(query))
            elif path == "/api/demo/simulation/history":
                self._json(HTTPStatus.OK, self.server.app.simulation_runs(query))
            elif path.startswith("/api/demo/simulation/history/"):
                run_id = path.removeprefix("/api/demo/simulation/history/")
                self._json(HTTPStatus.OK, self.server.app.simulation_run(run_id))
            elif path == "/api/demo/navigation/options":
                self._json(HTTPStatus.OK, self.server.app.navigation_options())
            elif path == "/api/demo/infrastructure-map":
                self._json(HTTPStatus.OK, self.server.app.infrastructure_overview(query))
            elif path == "/api/demo/infrastructure-map/overuse":
                self._json(HTTPStatus.OK, self.server.app.infrastructure_overuse(query))
            elif path == "/api/demo/infrastructure-map/office":
                self._json(HTTPStatus.OK, self.server.app.infrastructure_office(query))
            elif path == "/api/demo/savings-portfolio/options":
                self._json(HTTPStatus.OK, self.server.app.savings_portfolio_options())
            elif path == "/api/operations/offices":
                self._json(HTTPStatus.OK, self.server.app.operations_offices())
            elif path == "/api/incidents":
                self._json(HTTPStatus.OK, self.server.app.incidents.list(query))
            elif path == "/api/automation":
                self._json(HTTPStatus.OK, self.server.app.automation.list(query))
            elif path.startswith("/api/automation/"):
                self._json(HTTPStatus.OK, self.server.app.automation.details(unquote(path.removeprefix("/api/automation/"))))
            elif path == "/api/operations":
                self._json(HTTPStatus.OK, self.server.app.work_list(query))
            elif path == "/api/operations/notifications":
                self._json(HTTPStatus.OK, self.server.app.work_notifications(query["office_id"][0]))
            elif path == "/api/operations/templates":
                self._json(HTTPStatus.OK, self.server.app.work_templates(query))
            elif path.startswith("/api/operations/"):
                work_id, separator, version = path.removeprefix("/api/operations/").partition("/photo/")
                if separator:
                    photo = self.server.app.work_photo(unquote(work_id), int(version))
                    self._send(HTTPStatus.OK, photo, "image/jpeg")
                else:
                    self._json(HTTPStatus.OK, self.server.app.work_card(unquote(work_id)))
            elif path == "/api/registry":
                self._json(HTTPStatus.OK, self.server.app.registry_list(query))
            elif path == "/api/registry-export":
                self._send(HTTPStatus.OK, self.server.app.registry_export(query), "text/csv; charset=utf-8",
                           attachment="office-registry.csv")
            elif path == "/api/registry-configuration":
                self._json(HTTPStatus.OK, self.server.app.registry_configuration())
            elif path.startswith("/api/registry/"):
                self._json(HTTPStatus.OK, self.server.app.office_card(unquote(path.removeprefix("/api/registry/"))))
            elif path == "/api/office-energy":
                self._json(HTTPStatus.OK, self.server.app.office_ledger({"office_id": query["office_id"][0]}))
            elif path == "/api/office-energy/receipts":
                payload = {"office_id": query["office_id"][0]}
                self._json(HTTPStatus.OK, self.server.app.office_ledger(payload, "receipt-history"))
            elif path == "/api/reading-options":
                self._json(HTTPStatus.OK, self.server.app.reading_options(query))
            elif path == "/api/imports":
                office_id = query.get("office_id", [""])[0]
                self._json(HTTPStatus.OK, self.server.app.saved_imports(office_id))
            elif path.startswith("/api/imports/"):
                token, _, export = path.removeprefix("/api/imports/").partition("/")
                if export in {"export.csv", "export.xlsx"}:
                    extension = export.split(".")[1]
                    body, content_type = self.server.app.export_import(token, extension)
                    self._send(HTTPStatus.OK, body, content_type, attachment=f"energy-report.{extension}")
                elif not export:
                    self._json(HTTPStatus.OK, self.server.app.saved_import(token))
                else:
                    raise LookupError("Формат выгрузки недоступен.")
            elif path.startswith("/api/sample/"):
                csv_text = self.server.app.sample(path.removeprefix("/api/sample/"))
                self._send(HTTPStatus.OK, csv_text.encode("utf-8"), "text/csv; charset=utf-8",
                           attachment="example-readings.csv")
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Страница не найдена."})
        except PermissionError as error:
            self._json(HTTPStatus.FORBIDDEN, {"error": str(error)})
        except KeyError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": f"Нет обязательного параметра: {error.args[0]}."})
        except LookupError as error:
            self._json(HTTPStatus.GONE if path.startswith("/api/sample/") else HTTPStatus.NOT_FOUND,
                       {"error": str(error)})
        except ValueError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except DatabaseError:
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Хранилище PostgreSQL недоступно."})

    def do_POST(self):
        if not self._local_request():
            self._json(HTTPStatus.FORBIDDEN, {"error": "Используйте настроенный адрес сервера."})
            return
        app = self.server.app
        auth = app.auth
        try:
            actor = auth.lookup(self._cookie_token()) if auth is not None else None
        except DatabaseError:
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Хранилище PostgreSQL недоступно."})
            return
        path = self.path
        if auth is not None and actor is None and path not in {"/api/auth/login", "/api/auth/logout"}:
            self._json(HTTPStatus.UNAUTHORIZED, {"error": "Войдите в учётную запись."})
            return
        context = REQUEST_ACTOR.set(actor)
        try:
            self._post(path, app)
        finally:
            REQUEST_ACTOR.reset(context)

    def _post(self, path, app):
        commands = {"/api/demo": app.demo, "/api/preview": app.preview, "/api/confirm": app.confirm,
                    "/api/registry-configuration/field": app.save_registry_field,
                    "/api/registry-configuration/dictionary": app.save_registry_dictionary,
                    "/api/registry/create": app.create_office, "/api/registry/update": app.update_office,
                    "/api/operations/notifications/read": app.read_work_notification,
                    "/api/operations/create": app.create_work, "/api/operations/transition": app.transition_work,
                    "/api/operations/complete": app.complete_work,
                    "/api/operations/savings": app.work_savings,
                    "/api/incidents/register": app.incidents.register, "/api/incidents/work": app.incidents.create_work,
                    "/api/demo/anomalies": app.daily_diagnosis,
                    "/api/automation/save": app.automation.save, "/api/automation/status": app.automation.set_status,
                    "/api/automation/preview": app.automation.preview, "/api/automation/execute": app.automation.execute,
                    "/api/operations/template": app.create_template,
                    "/api/operations/template/update": app.update_template,
                    "/api/operations/generate": app.generate_work, "/api/access/users": app.create_user,
                    "/api/demo/navigation": app.navigation_compare,
                    "/api/demo/savings-portfolio": app.savings_portfolio,
                    "/api/demo/simulation": compare_crews, "/api/demo/simulation/aging": compare_aging,
                    "/api/demo/simulation/closure": compare_closure,
                    "/api/demo/simulation/crisis": compare_crisis,
                    "/api/demo/simulation/modernization": compare_modernization,
                    "/api/demo/simulation/monte-carlo": compare_recovery,
                    "/api/demo/simulation/history/repeat": app.repeat_simulation,
                    "/api/demo/simulation/office": app.simulate_office}
        for command in ("configure", "replace", "tariff", "ocr", "preview", "confirm", "calculate",
                        "receipt-ocr", "receipt-compare"):
            commands[f"/api/office-energy/{command}"] = lambda payload, command=command: app.office_ledger(payload, command)
        auth_paths = {"/api/auth/login", "/api/auth/logout"} if app.auth is not None else set()
        if path not in commands.keys() | auth_paths:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Команда не найдена."})
            return
        cookie = None
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Пустой или слишком большой запрос."})
                return
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Ожидается запрос JSON.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Ожидается объект с параметрами сценария.")
            if path == "/api/auth/login":
                token = app.auth.login(payload["username"], payload["password"])
                app.auth.logout(self._cookie_token())
                cookie = self._set_cookie(token, app.auth.session_seconds)
                result = {"authenticated": True}
            elif path == "/api/auth/logout":
                app.auth.logout(self._cookie_token())
                cookie = self._set_cookie("", 0)
                result = {"authenticated": False}
            else:
                result = commands[path](payload)
        except InvalidCredentials:
            self._json(HTTPStatus.UNAUTHORIZED, {"error": "Неверное имя пользователя или пароль."})
        except PermissionError as error:
            self._json(HTTPStatus.FORBIDDEN, {"error": str(error)})
        except KeyError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": f"Нет обязательного поля: {error.args[0]}."})
        except (OfficeConflict, WorkConflict, AccountConflict, ReplayUnavailable, ReceiptConflict) as error:
            self._json(HTTPStatus.CONFLICT, {"error": str(error)})
        except LookupError as error:
            self._json(HTTPStatus.GONE if path == "/api/confirm" else HTTPStatus.NOT_FOUND,
                       {"error": str(error)})
        except (TypeError, ValueError, OSError, csv.Error, DecimalException,
                OverflowError, IntegrityError) as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except DatabaseError:
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Хранилище PostgreSQL недоступно."})
        else:
            self._json(HTTPStatus.OK, result, cookie=cookie)

    def log_message(self, *_):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--public-origin", default=os.environ.get("PEI_PUBLIC_ORIGIN"))
    parser.add_argument("--archive", type=Path, default=Path("dataset/pei-demo-2026q3-v1.zip"))
    parser.add_argument("--db-schema", help="PostgreSQL schema (default PEI_DB_SCHEMA or pei_demo)")
    parser.add_argument("--demo-users", action="store_true", help="seed five accounts and require local login")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be in the range 0–65535")
    try:
        if args.public_origin is not None:
            origin = urlsplit(args.public_origin)
            if (origin.scheme not in {"http", "https"} or not origin.hostname or origin.username is not None
                    or args.public_origin != f"{origin.scheme}://{origin.netloc}"):
                raise ValueError("--public-origin должен содержать схему, хост и необязательный порт.")
            _ = origin.port
        elif args.bind != "127.0.0.1":
            raise ValueError("Для внешней привязки укажите --public-origin.")
        database = Database(schema=args.db_schema)
        with DemoArchive(args.archive) as archive:
            app = WebDemo(archive, database, demo_users=args.demo_users)
            try:
                with DemoHTTPServer((args.bind, args.port), app, public_origin=args.public_origin) as server:
                    print(args.public_origin or f"http://127.0.0.1:{server.server_port}", flush=True)
                    server.serve_forever()
            finally:
                app.close()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, DatabaseError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
