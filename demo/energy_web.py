"""Serve the PEI browser demo directly or behind Caddy."""

import base64
import binascii
import csv
import json
from collections import OrderedDict
from contextlib import ExitStack
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zoneinfo import ZoneInfo

from backend.analytics.anomalies import analyze_anomalies, resource_anomaly_policy
from backend.analytics.night import detect_night_overuse, night_episode_dates
from backend.database import Database, write_transaction
from backend.resources.file_import import normalize_readings_file
from backend.resources.file_export import write_charge_xlsx
from backend.resources.service import write_charge_csv
from backend.resources.repository import ResourceStore, utc_text
from backend.savings.portfolio import MAX_ITEMS, plan_portfolio, validate_amount
from backend.savings.recommendations import recommend_daily
from backend.simulation.navigation import compare_routes
from demo import meter_ocr, office_energy, receipt_ocr
from demo.access import AuthStore
from demo.automation import AutomationRules
from demo.import_history import ImportHistory
from demo.home_rollup import charge_rollup, working_charges
from demo.incidents import IncidentService
from demo.infrastructure_map import InfrastructureMap
from demo.navigation import reference_case
from demo.navigation_archive import ARCHIVE_OFFICES, build_archive_case
from demo.office_registry import OfficeRegistry, _legacy_schedule
from demo.geography import GeographyImport, address_candidates, known_coordinates
from demo.operations import SCHEDULED, TRANSITIONS, OperationsStore
from demo.receipt_comparison import ReceiptComparisons
from demo.road_routing import RoadRouting
from demo.savings_portfolio_data import archive_portfolio_candidates, portfolio_evidence
from demo.portfolio_import import amount as portfolio_amount, import_measures, install_portfolio_columns
from demo.savings_verification import SavingsVerification
from demo.simulation_history import SimulationHistory
from demo.simulation_office import OfficeSimulation, replay_office_run
from demo.work_evidence import completion_checklist, normalize_photo, prepare_completion
from demo.workflow_bridge import archive_rows
from demo.workflow_hourly import RegistrySchedule, prepare_hourly, report_hourly, run_hourly
from demo.workflow_monthly import archive_receipt_snapshot, monthly_archive_estimate, prepare_monthly, report_monthly, run_monthly


MAX_FILE = 6 * 1024 * 1024
MAX_BODY = MAX_FILE * 4 // 3 + 4096
MAX_PREVIEWS = 12
STATIC_ROOT = Path(__file__).resolve().with_name("web_static")
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/resources": ("index.html", "text/html; charset=utf-8"),
    "/copilot": ("copilot.html", "text/html; charset=utf-8"),
    "/financial": ("financial.html", "text/html; charset=utf-8"),
    "/openapi.yaml": ("openapi.yaml", "application/yaml; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/russian-post.svg": ("russian-post.svg", "image/svg+xml"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/registry": ("registry.html", "text/html; charset=utf-8"),
    "/registry/settings": ("registry.html", "text/html; charset=utf-8"),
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
    "/geography/import": ("geography-import.html", "text/html; charset=utf-8"),
    "/data-import": ("data-import.html", "text/html; charset=utf-8"),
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
PUBLIC_PATHS = {"/openapi.yaml", "/login", "/login.js", "/app.css", "/theme.js", "/russian-post.svg"}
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
    def __init__(self, archive, database=None, *, demo_users=False, public=False, admin_password=None):
        if public and demo_users:
            raise ValueError("Демо-учётные записи недоступны на внешнем стенде.")
        self.archive = archive
        self.demo_users = demo_users
        self.office_simulation = OfficeSimulation(archive)
        self.infrastructure_map = InfrastructureMap(archive)
        self.road_routing = RoadRouting()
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
                connection.execute("""CREATE TABLE IF NOT EXISTS portfolio_measure (
                    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    owner text NOT NULL, office_id text NOT NULL, title text NOT NULL,
                    resource text NOT NULL, capex_rub numeric(14,2) NOT NULL,
                    annual_net_savings_rub numeric(14,2) NOT NULL)""")
                install_portfolio_columns(connection)
                have_accounts = connection.execute("SELECT to_regclass('access_user') IS NOT NULL AS enabled").fetchone()["enabled"]
            self.auth = AuthStore(self.database, public=public) if public or demo_users or have_accounts else None
            if self.auth is not None:
                lifetime.callback(self.auth.close)
                if public:
                    self.auth.initialize_public(admin_password)
            self.registry = OfficeRegistry(self.database)
            lifetime.callback(self.registry.close)
            self.registry.seed(archive_rows(archive, "offices"), dataset_id)
            self.geography_import = GeographyImport(self.registry)
            if demo_users:
                self.geography_import.seed_demo()
                default_office = archive.offices.get("DEMO-OPS-0012") if archive.manifest["dataset_schema_version"] == 1 else None
                default_office = default_office or next(iter(archive.offices.values()))
                self.auth.seed_demo(office_id=default_office.id, region_id=default_office.region_id)
            self.import_history = ImportHistory(self.database)
            lifetime.callback(self.import_history.close)
            self.simulation_history = SimulationHistory(self.database, dataset_id)
            lifetime.callback(self.simulation_history.close)
            self.ledger = ResourceStore(self.database)
            lifetime.callback(self.ledger.close)
            self.receipts = ReceiptComparisons(self.ledger)
            self.operations = OperationsStore(
                self.database, configured_work_types=lambda: self.registry.dictionary_options("work_types"),
            )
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
        return {"enabled": self.auth is not None, "demo_users": self.demo_users, "username": actor.username if actor else None,
                "role": actor.role if actor else None, "permissions": sorted(actor.permissions) if actor else [],
                "scope_office_id": actor.office_id if actor else None, "scope_region_id": actor.region_id if actor else None}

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

    def _scoped_offices(self, action):
        scope = self._scope_filters(action)
        page_size = 500
        offset = 0
        while True:
            rows = self.registry.list_offices(limit=page_size, offset=offset, **scope)
            yield from rows
            if len(rows) < page_size:
                return
            offset += page_size

    @property
    def offices(self):
        return [{"id": row["id"], "code": row["code"], "name": row["name"], "address_label": row["address_label"],
                 "region_id": row.get("region_id") or self.archive.offices[row["id"]].region_id,
                 "group_id": row.get("group_id"), "timezone": self.archive.offices[row["id"]].timezone,
                 "resources": [resource for resource in self.archive.resources if (row["id"], resource) in self.archive.applicability]}
                for row in self._scoped_offices("energy.read") if row["id"] in self.archive.offices]

    def simulation_office_options(self):
        # Registry membership may have changed since the immutable archive was built.
        offices = [{"id": row["id"], "code": row["code"], "name": row["name"],
                    "address_label": row["address_label"], "region_id": row["region_id"],
                    "group_id": row.get("group_id"), "timezone": row["timezone"]}
                   for row in self._scoped_offices("energy.read") if row["id"] in self.archive.offices]
        return {"offices": offices, "date_min": self.office_simulation.date_min,
                "date_max": self.office_simulation.date_max}

    def _require_simulation_office(self, office_id):
        if not isinstance(office_id, str) or office_id not in self.archive.offices:
            raise ValueError("Выберите отделение из списка.")
        office = self.registry.get(office_id)
        self._require("energy.read", office)
        if office["status"] == "archived":
            raise ValueError("Выберите отделение из списка.")

    def _simulation_scope_offices(self, selection):
        if not isinstance(selection, dict) or set(selection) - {"region_id", "group_id"}:
            raise ValueError("Некорректная область расчёта.")
        if not selection or any(not isinstance(value, str) or not value.strip() for value in selection.values()):
            raise ValueError("Выберите область или группу из реестра.")
        rows = [row for row in self._scoped_offices("energy.read")
                if row["id"] in self.archive.offices
                and all(row.get(key) == value for key, value in selection.items())]
        if not rows:
            raise ValueError("Нет доступных архивных ОПС в выбранной области или группе.")
        return rows

    def _simulation_scope(self, selection, as_of):
        rows = self._simulation_scope_offices(selection)
        assets = []
        for row in rows:
            catalog = self.office_simulation.catalog(row["id"], as_of)
            assets.extend({"id": item["id"], "office_id": row["id"], "age_years": item["age_years"],
                           "beta": 2, "eta_years": item["life_years"], "life_years": item["life_years"]}
                          for item in catalog["assets"])
        dataset = self.archive.manifest["dataset_id"]
        return {"assets": assets, "as_of": as_of, "dataset_id": dataset,
            "scope": {**selection, "office_ids": [row["id"] for row in rows], "as_of": as_of},
            "source": {"id": dataset, "origin": "synthetic", "table": "assets.csv",
                       "sha256": self.archive.manifest["files"]["assets.csv"]["sha256"], "as_of": as_of}}

    def simulate_staffing(self, payload):
        from demo.simulation_lab import compare_crews
        request = dict(payload)
        selection = request.pop("scope", None)
        return compare_crews(request, scoped=None if selection is None else
                             self._simulation_scope(selection, self.office_simulation.date_max))

    def simulate_aging(self, payload):
        from demo.simulation_lab import compare_aging
        request = dict(payload)
        selection = request.pop("scope", None)
        return compare_aging(request, scoped=None if selection is None else
                             self._simulation_scope(selection, self.office_simulation.date_max))

    def simulate_modernization(self, payload):
        from demo.simulation_modernization import compare_modernization
        request = dict(payload)
        selection = request.pop("scope", None)
        return compare_modernization(request, scoped=None if selection is None else
                                    self._simulation_scope(selection, "2026-01-01"))

    def simulate_closure(self, payload):
        from demo.scoped_closure import compare_scoped_closure
        from demo.simulation_closure import compare_closure

        request = dict(payload)
        selection = request.pop("scope", None)
        if selection is None:
            return compare_closure(request)
        rows = self._simulation_scope_offices(selection)
        office_ids = [row["id"] for row in rows]
        result = compare_scoped_closure(self.archive, office_ids, request)
        return {**result, "scope": {**selection, "office_ids": office_ids}}

    def simulate_crisis(self, payload):
        from demo.simulation_crisis import compare_crisis
        from demo.workflow_bridge import archive_rows
        request = dict(payload)
        selection = request.pop("scope", None)
        if selection is None:
            return compare_crisis(request)
        rows = self._simulation_scope_offices(selection)
        office_ids = {row["id"] for row in rows}
        incidents = [row for row in archive_rows(self.archive, "incidents")
                     if row["office_id"] in office_ids and row["opened_at"].startswith("2026-01-20")
                     and row["restoration_minutes"] and row["estimated_loss_rate_rub_hour"]]
        if not incidents:
            raise ValueError("Для выбранных ОПС нет архивных аварий 20 января 2026 года с длительностью и оценкой потерь.")
        if len(incidents) > 500:
            raise ValueError("Для кризисной модели выберите группу не более чем с 500 архивными авариями.")
        return compare_crisis(request, scoped={"incidents": incidents,
            "scope": {**selection, "office_ids": [row["id"] for row in rows], "event_date": "2026-01-20"},
            "source": {"id": self.archive.manifest["dataset_id"], "origin": "synthetic", "table": "incidents.csv",
                       "sha256": self.archive.manifest["files"]["incidents.csv"]["sha256"]}})

    def simulate_recovery(self, payload):
        from demo.simulation_monte_carlo import compare_recovery
        from demo.workflow_bridge import archive_rows
        request = dict(payload)
        selection = request.pop("scope", None)
        if selection is None:
            return compare_recovery(request)
        rows = self._simulation_scope_offices(selection)
        ids = {row["id"] for row in rows}
        incidents = [{"id": row["id"], "office_id": row["office_id"],
                      "restoration_hours": float(row["restoration_minutes"]) / 60,
                      "loss_per_hour": float(row["estimated_loss_rate_rub_hour"])}
                     for row in archive_rows(self.archive, "incidents")
                     if row["office_id"] in ids and row["restoration_minutes"]
                     and row["estimated_loss_rate_rub_hour"]]
        if not incidents:
            raise ValueError("Для выбранных ОПС нет архивных аварий с длительностью восстановления и оценкой потерь.")
        return compare_recovery(request, scoped={"incidents": incidents,
            "scope": {**selection, "office_ids": [row["id"] for row in rows], "incident_count": len(incidents)},
            "source": {"id": self.archive.manifest["dataset_id"], "origin": "synthetic", "table": "incidents.csv",
                       "sha256": self.archive.manifest["files"]["incidents.csv"]["sha256"]}})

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

    def _report_scope(self, query):
        regions = set(query.get("region", [])) - {""}
        group = query.get("group", [""])[0]
        office_id = query.get("office_id", [""])[0]
        return [row for row in self._scoped_offices("energy.read")
                if (not regions or row["region_id"] in regions)
                and (not group or row.get("group_id") == group)
                and (not office_id or row["id"] == office_id)]

    def home_summary(self, query):
        self._require("operations.read")
        points = self._report_scope(query)
        resource = query.get("resource", ["all"])[0]
        if resource != "all" and resource not in MONTHLY_RESOURCES:
            raise ValueError("Выберите один из четырёх ресурсов.")
        if not all(query.get(key) for key in ("start", "end", "reference_start", "reference_end")):
            raise ValueError("Укажите даты выбранного периода и периода сравнения.")
        start, end = (date.fromisoformat(query[key][0]) for key in ("start", "end"))
        prior_start, prior_end = (date.fromisoformat(query[key][0]) for key in ("reference_start", "reference_end"))
        ids = {point["id"] for point in points if point["id"] in self.archive.offices}
        resources = MONTHLY_RESOURCES if resource == "all" else (resource,)
        return {"office_count": len(points), "archive_office_count": len(ids),
                "overdue_works": self.operations.count_overdue([point["id"] for point in points]),
                "current": charge_rollup(self.archive, ids, resources, start, end),
                "reference": charge_rollup(self.archive, ids, resources, prior_start, prior_end),
                "working_current": working_charges(self.ledger, [row for row in points if row["dataset_id"] is None],
                                                   resources, start, end),
                "source": self.archive.evidence()}

    def financial_offices(self, query=None):
        self._require("operations.read")
        return [{"id": row["id"], "name": row["name"]} for row in self._report_scope(query or {})
                if row["id"] in self.archive.offices]

    def financial_inputs(self, query):
        points = self.financial_offices(query)
        resource = query.get("resource", ["electricity"])[0]
        if resource != "all" and (resource not in MONTHLY_RESOURCES or resource not in self.archive.resources):
            raise ValueError("Выберите ресурс.")
        end = date.fromisoformat(query["end"][0]) if "end" in query else self.archive.end
        last = end - timedelta(days=1) if end > date.min else end
        quarter_start = last.replace(month=3 * ((last.month - 1) // 3) + 1, day=1)
        start = date.fromisoformat(query["start"][0]) if "start" in query else max(self.archive.start, quarter_start)
        if not self.archive.start <= start < end <= self.archive.end or (end - start).days > 366:
            raise ValueError("Выберите период до 366 дней в пределах архива.")
        office_ids = [point["id"] for point in points]
        selected = sorted(MONTHLY_RESOURCES & self.archive.resources.keys()) if resource == "all" else (resource,)
        assessments = [assessment for item in selected
                       for assessment in self.savings_verification.list_for_offices(office_ids, item, start, end)]
        return points, resource, start, end, assessments

    def _portfolio_catalog(self, scope):
        with self.database.connect() as connection:
            rows = connection.execute("""SELECT 'user-' || id AS id, office_id, title, resource,
                capex_rub, annual_net_savings_rub, coalesce(overlap_key, office_id || '/' || resource) AS overlap_key,
                mandatory, annual_gross_savings_rub, annual_incremental_opex_rub, estimation_method, source_id
                FROM portfolio_measure WHERE owner = %s AND office_id = ANY(%s) ORDER BY id""",
                (self._simulation_owner(), list(scope))).fetchall()
        return [*archive_portfolio_candidates(self.archive, scope), *rows]

    def savings_portfolio_options(self):
        offices = self.offices
        scope = {office["id"] for office in offices}
        return {"dataset_id": self.archive.manifest["dataset_id"], "offices": offices,
                "candidates": self._portfolio_catalog(scope), "evidence": portfolio_evidence(self.archive, scope)}

    def save_portfolio_measure(self, payload):
        scope = {office["id"] for office in self.offices}
        office = payload.get("office_id")
        if not isinstance(office, str) or office not in scope:
            raise ValueError("Выберите доступное отделение.")
        title, resource = payload.get("title"), payload.get("resource")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 160 or resource not in ("heat", "electricity", "water"):
            raise ValueError("Укажите название мероприятия и ресурс.")
        with self.database.connect() as connection:
            return connection.execute("""INSERT INTO portfolio_measure
                (owner,office_id,title,resource,capex_rub,annual_net_savings_rub)
                VALUES (%s,%s,%s,%s,%s,%s) RETURNING 'user-' || id AS id,
                office_id,title,resource,capex_rub,annual_net_savings_rub""",
                (self._simulation_owner(), office, title.strip(), resource,
                 validate_amount(payload.get("capex_rub")), portfolio_amount(str(payload.get("annual_net_savings_rub")), signed=True))).fetchone()

    def preview_portfolio_import(self, payload):
        self._require("registry.update")
        return import_measures(self.database, self._simulation_owner(), self.offices, payload)

    def confirm_portfolio_import(self, payload):
        self._require("registry.update")
        return import_measures(self.database, self._simulation_owner(), self.offices, payload, confirm=True)

    def savings_portfolio(self, payload):
        candidates = self._portfolio_catalog({office["id"] for office in self.offices})
        return {**plan_portfolio(candidates, payload), "dataset_id": self.archive.manifest["dataset_id"],
                "source": "illustrative-eco-03/1 + user catalog"}

    def _registry_filters(self, query):
        scope = self._scope_filters("registry.read")
        def first(field, default=""):
            return query.get(field, [default])[0]

        key, value = first("field"), first("value")
        if bool(key) != bool(value):
            raise ValueError("Укажите дополнительное поле и его значение.")
        return {
            "query": first("query"), "region_id": first("region_id") or None,
            "group_id": first("group_id") or None,
            "kind": first("kind") or None, "status": first("status") or None,
            "include_archived": first("include_archived") == "1",
            "working_only": first("working_only") == "1",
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
        columns = ("code", "name", "region_id", "group_id", "type", "status", "address_label", "area_m2", "timezone")
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow((*columns, *(_registry_csv_text(f"{field['key']} · {field['label']}") for field in fields)))
        for office in self.registry.export_offices(**filters):
            custom = office.get("custom_fields", {})
            values = [_registry_csv_text(office.get(key)) for key in columns]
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
        groups = [{"id": row["id"], "region_id": row["region_id"], "type": row["type"], "name": row["name"]}
                  for row in archive_rows(self.archive, "office_groups")] if self.archive.has_table("office_groups") else []
        zones = {}
        if self.archive.has_table("climate_points"):
            for row in archive_rows(self.archive, "climate_points"):
                if row.get("timezone"):
                    zones.setdefault(row["region_id"], set()).add(row["timezone"])
        regions = []
        if self.archive.has_table("regions"):
            for row in archive_rows(self.archive, "regions"):
                candidates = zones.get(row["id"], set())
                regions.append({"id": row["id"], "name": row["name"],
                                "timezone": next(iter(candidates)) if len(candidates) == 1 else None})
        return {**self.registry.configuration(), "groups": groups, "regions": regions}

    def save_registry_field(self, payload):
        self._require("registry.configure")
        return self.registry.save_configuration(payload)

    def save_registry_dictionary(self, payload):
        self._require("registry.configure")
        return self.registry.save_configuration(payload, dictionary=True)

    def office_card(self, office_id):
        office = self.registry.get(office_id)
        self._require("registry.read", office)
        actor = REQUEST_ACTOR.get()
        can_update = actor is None or actor.can("registry.update", office_id=office_id, region_id=office["region_id"])
        return {"office": _registry_card(office), "history": self.registry.history(office_id),
                "photo_id": self.registry.photo_id(office_id),
                "responsible_candidates": self._office_responsibles(office_id, office["region_id"]) if can_update else []}

    def _office_responsibles(self, office_id, region_id):
        return self.auth.office_responsibles(office_id, region_id) if self.auth is not None else []

    def office_photo(self, office_id, photo_id):
        self._require("registry.read", self.registry.get(office_id))
        return self.registry.photo(office_id, photo_id)

    def upload_office_photo(self, payload):
        office_id = payload["office_id"]
        self._require("registry.update", self.registry.get(office_id))
        photo = normalize_photo(payload["photo_base64"])
        photo_id = self.registry.set_photo(office_id, photo, payload["expected_photo_id"], self._actor_name())
        return {"photo_id": photo_id}

    def office_comparison_options(self):
        return {"offices": [{"id": row["id"], "name": row["name"], "code": row["code"]}
                            for row in self._scoped_offices("energy.read")],
                "archive_start": self.archive.start, "archive_end": self.archive.end}

    def compare_office_intensity(self, payload):
        from backend.analytics.metrics import summarize
        from backend.resources.service import charge_snapshot

        ids = payload.get("office_ids")
        if (not isinstance(ids, list) or len(ids) != 2 or not all(isinstance(item, str) for item in ids)
                or ids[0] == ids[1]):
            raise ValueError("Выберите два разных отделения.")
        resource = payload.get("resource")
        if resource not in self.archive.resources or resource not in MONTHLY_RESOURCES:
            raise ValueError("Выберите ресурс для сравнения.")
        start, end = self._work_range(payload)
        cards = [self.registry.get(office_id) for office_id in ids]
        for card in cards:
            self._require("energy.read", card)
            if card["status"] == "archived":
                raise ValueError("Укажите отделения с действующими карточками.")
        archived = [self.archive.offices[key] for key in ids if key in self.archive.offices]
        applicable = self.archive.applicable(resource, archived)
        observations = {key: [] for key in ids}
        archive_start, archive_end = max(start, self.archive.start), min(end, self.archive.end)
        if archived and archive_start < archive_end:
            for row in self.archive.daily(resource, archived, archive_start, archive_end):
                observations[row.office_id].append(row)
        results = []
        days = (end - start).days
        for card in cards:
            key = card["id"]
            archive_office = self.archive.offices.get(key)
            matched_days = visitor_matched_days = None
            value = per_visitor = None
            status = "unavailable"
            if archive_office is not None:
                if key not in applicable:
                    status = "not_applicable"
                else:
                    summary = summarize(observations[key], [archive_office], resource=resource, start=start, end=end)
                    matched = summary["coverage"]["intensity_matched_office_days"]
                    matched_days = matched["per_square_meter"]
                    visitor_matched_days = matched["per_visitor"]
                    if matched_days == days:
                        value = summary["intensity"]["per_square_meter"]
                    if visitor_matched_days == days:
                        per_visitor = summary["intensity"]["per_visitor"]
            else:
                if not any(item.include_in_total and item.meter.resource == resource for item in self.ledger.meters(key)):
                    status = "not_applicable"
                else:
                    area = card.get("heated_area_m2") if resource == "heat" else None
                    area = area or card.get("area_m2")
                    snapshot = charge_snapshot(self.ledger, office_id=key, region_id=card["region_id"],
                                               timezone_name=card["timezone"],
                                               start=office_energy.period_date(start.isoformat(), card),
                                               end=office_energy.period_date(end.isoformat(), card))
                    total = next(item for item in snapshot["resources"] if item["resource"] == resource)
                    if (area and Decimal(area) > 0 and not total["estimated"] and total["quantity"] is not None
                            and total["unit"] == self.archive.resources[resource]):
                        value = Decimal(total["quantity"]) / Decimal(area)
                        matched_days = days
            results.append({"office_id": key, "name": card["name"], "status": "available" if value is not None else status,
                            "per_square_meter": value, "matched_days": matched_days,
                            "per_visitor": per_visitor, "visitor_matched_days": visitor_matched_days,
                            "source": "archive" if archive_office is not None else "ledger"})
        return {"unit": self.archive.resources[resource], "days": days, "offices": results}

    def office_passport(self, office_id):
        office = self.registry.get(office_id)
        self._require("registry.read", office)
        self._require("operations.read", office)
        items = self.operations.list_work(office_id=office_id)
        active = sorted((item for item in items if item["status"] in SCHEDULED), key=lambda item: item["due_at"])
        fields = ("id", "code", "name", "address_label", "status", "schedule", "timezone",
                  "responsible_name", "responsible_login", "responsible_role")
        return {"office": {key: office.get(key) for key in fields},
                "open_work_count": len(active),
                "works": [{key: item[key] for key in ("id", "title", "status", "due_at", "planned_day")}
                          for item in active[:10]]}

    def create_office(self, payload):
        self._require("registry.create", payload)
        changes = _registry_payload(payload)
        if changes.get("responsible_login"):
            raise ValueError("Учётную запись ответственного можно выбрать в сохранённой карточке.")
        source = self._fill_registry_coordinates(changes)
        row = self.registry.create(changes, self._actor_name(), geography_source=source)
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
        region_id = changes.get("region_id", office["region_id"])
        login = changes.get("responsible_login", office.get("responsible_login"))
        if login and (login != office.get("responsible_login") or region_id != office["region_id"]):
            if login not in self._office_responsibles(office["id"], region_id):
                raise ValueError("Выберите ответственного из учётных записей этого отделения или региона.")
        source = self._fill_registry_coordinates(changes, office)
        row = self.registry.update(office["id"], changes, payload["expected_version"], self._actor_name(),
                                   geography_source=source)
        return self.office_card(row["id"])

    def _fill_registry_coordinates(self, changes, current=None):
        token = changes.pop("geocode_token", None)
        office = {**(current or {}), **changes}
        if token:
            match = self.geography_import.resolve_address_token(
                token, office.get("address_label"), office.get("region_id"), self._actor_name(),
            )
            changes.update(lat=match["lat"], lon=match["lon"])
            return match["source"]
        keys = ("address_label", "region_id")
        address_changed = current is None or any(office.get(key) != current.get(key) for key in keys)
        if not address_changed:
            return None
        if any(changes.get(key) not in (None, "") for key in ("lat", "lon")):
            return None
        result = known_coordinates(office.get("address_label"), office.get("region_id"))
        changes.update({key: result[key] if result else None for key in ("lat", "lon")})
        return result["source"] if result else None

    def registry_geocode(self, payload):
        office_id = payload.get("id")
        if office_id:
            self._require("registry.update", self.registry.get(office_id))
        else:
            self._require("registry.create", payload)
        address, region_id = payload.get("address_label"), payload.get("region_id")
        if payload.get("search") is True:
            if not isinstance(region_id, str) or not region_id.strip():
                raise ValueError("Выберите регион для поиска адреса.")
            region = self.infrastructure_map.source.region_names.get(region_id)
            candidates = address_candidates(address, region)
            return {"configured": candidates is not None, "candidates": [
                {**candidate, "token": self.geography_import.address_token(address, region_id, candidate, self._actor_name())}
                for candidate in (candidates or [])
            ]}
        return {"match": known_coordinates(address, region_id)}

    def office_ledger(self, payload, command="status"):
        office_id = payload["office_id"]
        if not isinstance(office_id, str) or not office_id:
            raise ValueError("Выберите отделение в реестре.")
        office = self.registry.get(office_id)
        self._require("energy.read", office)
        archive_office = self.archive.offices.get(office_id)
        if office["status"] == "archived":
            raise ValueError("Выберите отделение, которое не находится в архиве реестра.")
        if archive_office is not None and command not in ("status", "receipt-ocr", "receipt-compare", "receipt-history"):
            raise ValueError("Для архива внесите показания на странице «Потребление и расходы».")

        actor = REQUEST_ACTOR.get()
        scope = {"office_id": office_id, "region_id": office["region_id"]}
        manager = actor is None or (archive_office is None and actor.can("energy.ledger.write", **scope))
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
            if archive_office is None:
                return {"receipt": self.receipts.save(office, payload, self._actor_name())}

            def snapshot(inputs):
                return archive_receipt_snapshot(
                    self.archive, archive_office, inputs["resource"],
                    date.fromisoformat(inputs["start"]), date.fromisoformat(inputs["end"]),
                    database=self.database,
                )

            return {"receipt": self.receipts.save(office, payload, self._actor_name(), archive_snapshot=snapshot)}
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

        if archive_office is not None:
            return {"name": office["name"], "timezone": archive_office.timezone, "meters": [], "tariffs": [],
                    "archive_receipt": True,
                    "receipt_resources": [resource for resource in sorted(MONTHLY_RESOURCES)
                                          if (office_id, resource) in self.archive.applicability],
                    "can_configure": False, "can_import": manager or "energy.import" in actor.permissions,
                    "can_approve": manager or "energy.approve" in actor.permissions}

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
            estimated_key = "estimated_allocation_present"
        else:
            entry = report["accounting"]
            dates = report["period"]
            resource, unit = entry["resource"], entry["unit"]
            estimated_key = "estimated"
        if entry is None:
            raise LookupError("Для этой партии нет расчёта выбранного периода.")
        calculation = {
            "id": entry["calculation_id"], "office_id": report["office_id"], "start": dates["start"],
            "end": dates["end_exclusive"], "currency": "RUB",
            "resources": [{
                "resource": resource, "unit": unit, "quantity": entry["quantity"],
                "variable_charge_rub": entry["variable_charge_rub"], "issues": entry["issues"],
                "estimated": bool(entry.get(estimated_key)),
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
        regions = {row["id"]: row["name"] for row in archive_rows(self.archive, "regions")} if self.archive.has_table("regions") else {}
        offices = [{**{key: row.get(key) for key in ("id", "name", "region_id", "group_id", "timezone")},
                    "region_name": regions.get(row["region_id"], row["region_id"])}
                   for row in self._scoped_offices("operations.read")]
        return {"dataset_id": self.archive.manifest["dataset_id"], "offices": offices}

    @staticmethod
    def _road_point(office):
        if (office["dataset_id"] is not None or office["status"] == "archived"
                or office["lat"] is None or office["lon"] is None):
            return None
        return {
            "id": office["id"], "code": office["code"], "name": office["name"],
            "region_id": office["region_id"], "address_label": office["address_label"],
            "lat": float(office["lat"]), "lon": float(office["lon"]),
            "geography_source": office.get("geography_source"),
        }

    def import_geography(self, payload, *, confirm=False):
        self._require("registry.configure")
        return self.geography_import.run(payload, self._actor_name(), confirm=confirm)

    def road_offices(self):
        filters = self._scope_filters("operations.read")
        points = []
        offset = 0
        while offices := self.registry.list_offices(limit=100, offset=offset, **filters):
            points.extend(point for office in offices if (point := self._road_point(office)) is not None)
            offset += len(offices)
        routing = self.road_routing
        return {"offices": points, "routing_enabled": routing.routing_enabled,
                "tile_url": routing.tile_url, "dataset": routing.dataset if routing.routing_enabled else None,
                "tile_error": routing.tile_error,
                "can_import": REQUEST_ACTOR.get() is None or "registry.configure" in REQUEST_ACTOR.get().permissions}

    def road_route(self, payload):
        self._require("operations.read")
        ids = payload.get("office_ids")
        if (not isinstance(ids, list) or not 2 <= len(ids) <= 8
                or any(not isinstance(value, str) or not 1 <= len(value) <= 100 for value in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("Выберите от 2 до 8 разных отделений.")
        points = []
        for office_id in ids:
            point = self._road_point(self._work_office(office_id))
            if point is None:
                raise ValueError("Для дорожного маршрута нужны действующие карточки с заданными координатами.")
            points.append(point)
        return self.road_routing.route(points)

    def navigation_options(self):
        scope_ids = {office["id"] for office in self.operations_offices()["offices"]}
        return {"archive_available": self.archive.manifest["dataset_schema_version"] == 1 and ARCHIVE_OFFICES <= scope_ids and ARCHIVE_OFFICES <= self.archive.offices.keys(),
                "crews": self.incidents.list_crews(scope_ids)}

    def navigation_compare(self, payload):
        self._require("operations.read")
        case = payload.get("case")
        if case == "reference":
            return compare_routes(reference_case(payload))
        if case == "incidents":
            return self.incidents.compare_routes(payload)
        if case == "create_crew":
            return self.incidents.create_crew(payload)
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
        office_id = values.get("office_id")
        if office_id:
            office = self._work_office(office_id)
            offices = {office_id: office}
        else:
            offices = {office["id"]: office for office in self._scoped_offices("operations.read")}
        start, end = self._work_range(values)
        now = datetime.now(timezone.utc)
        rows = self.operations.list_work(
            office_ids=offices.keys(), start=start, end=end, status=values.get("status") or None, as_of=now,
        )
        return {"works": [self._work_rights(row, offices[row["office_id"]]) for row in rows],
                "as_of": now, "timezone": offices[office_id]["timezone"] if office_id else None}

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

    def preview_generated_work(self, payload):
        office = self._work_office(payload["office_id"], writing=True, action="operations.template")
        start, end = self._work_range(payload)
        return self.operations.preview_generation(start, end, office_id=office["id"])

    def generate_work(self, payload):
        office = self._work_office(payload["office_id"], writing=True, action="operations.template")
        start, end = self._work_range(payload)
        created = self.operations.generate(start, end, self._actor_name(), office_id=office["id"],
                                           token=payload.get("token"))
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

    def _hourly_registry_schedule(self, office):
        current = self.registry.get(office.id)
        week = current.get("weekly_schedule")
        original = _legacy_schedule(self.archive.schedules[office.id])
        if week is not None and (week != original or current.get("schedule_exceptions") or current["timezone"] != office.timezone):
            return RegistrySchedule(current)
        return None

    def demo(self, payload):
        mode, office, options = self._selection(payload)
        if mode == "hourly":
            options["registry_schedule"] = self._hourly_registry_schedule(office)
        run = run_monthly if mode == "monthly" else run_hourly
        report = run(self.archive, office, database=self.database, **options)
        if mode == "monthly" and payload.get("include_archive_estimate") is True and report["status"] == "unavailable":
            report["archive_estimate"] = monthly_archive_estimate(self.archive, office, **options)
        return report

    def diagnosis_options(self):
        options = self.simulation_office_options()
        options["offices"].extend(
            {key: office[key] for key in ("id", "name", "region_id", "timezone")}
            for office in self._scoped_offices("energy.read") if office["dataset_id"] is None
        )
        return options

    def daily_diagnosis(self, payload):
        office_id = payload["office_id"]
        registry_office = self.registry.get(office_id)
        self._require("energy.read", registry_office)
        if registry_office["status"] == "archived":
            raise ValueError("Выберите действующее отделение.")
        resource = payload.get("resource")
        if not isinstance(resource, str) or resource not in MONTHLY_RESOURCES:
            raise ValueError("Выберите один из четырёх ресурсов.")
        start, end = self._work_range(payload)
        if registry_office["dataset_id"] is None:
            from demo.live_diagnosis import diagnose
            return diagnose(self.ledger, registry_office, resource, start, end)
        self._require_simulation_office(office_id)
        office = self.archive.offices[office_id]
        if not self.archive.start <= start < end <= self.archive.end:
            raise ValueError("Даты должны находиться внутри архива.")
        if not self.archive.applicable(resource, [office]):
            return {"analysis": {"status": "not_applicable"}, "recommendations": []}
        policy = resource_anomaly_policy(resource)
        history = max(self.archive.start, start - timedelta(days=policy.max_history_days))
        exclusions = self.archive.known_incident_dates({office_id}, history, start)
        excluded_dates = exclusions.get(office_id, ())
        night_dates = set()
        if resource == "electricity" and self.archive.has_table("electricity_hourly") is True:
            night_start = max(history, start - timedelta(days=42))
            hourly = (row for row in self.archive.hourly(office, night_start, end) if row.day not in excluded_dates)
            night = detect_night_overuse(hourly, office_id=office_id,
                                         timezone_name=office.timezone, start=start, end=end)
            night_dates = night_episode_dates(night)
        result = analyze_anomalies(self.archive.daily(resource, [office], history, end), start, end,
                                   policy=policy, night_evidence_dates=night_dates, excluded_training_dates=excluded_dates)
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
        zone = ZoneInfo(office.timezone)
        meters = []
        for entry in prepared.meters:
            meter = entry.meter
            boundaries = set()
            for start, end in (prepared.current_window, prepared.reference_window):
                left = max(start, meter.installed_at)
                right = min(end, meter.removed_at or end)
                if left < right:
                    boundaries.update((left, right))
            meters.append({
                "id": meter.id, "unit": meter.unit,
                "installed_at": utc_text(meter.installed_at),
                "removed_at": utc_text(meter.removed_at) if meter.removed_at else None,
                "boundaries": [moment.astimezone(zone).replace(tzinfo=None).isoformat()
                               for moment in sorted(boundaries)],
            })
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
                prepared = prepare_hourly(store, self.archive, office, **options, uploaded=uploaded,
                                          registry_schedule=self._hourly_registry_schedule(office))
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


def main():
    from demo.http_api import main as serve

    serve()


if __name__ == "__main__":
    main()
