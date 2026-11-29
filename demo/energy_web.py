"""Serve the local PEI browser demo on loopback."""

import argparse
import base64
import binascii
import csv
import hashlib
import json
import os
import sqlite3
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import DecimalException
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from backend.analytics.archive import DemoArchive
from backend.resources.file_import import normalize_readings_file
from backend.resources.repository import ResourceStore, utc_text
from demo.energy_workflow import _encode
from demo.import_history import ImportHistory
from demo.office_registry import OfficeConflict, OfficeRegistry
from demo.operations import OperationsStore, WorkConflict
from demo.workflow_bridge import archive_rows
from demo.workflow_hourly import prepare_hourly, report_hourly, run_hourly
from demo.workflow_monthly import prepare_monthly, report_monthly, run_monthly


MAX_FILE = 6 * 1024 * 1024
MAX_BODY = MAX_FILE * 4 // 3 + 4096
MAX_PREVIEWS = 12
STATIC_ROOT = Path(__file__).resolve().with_name("web_static")
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/registry": ("registry.html", "text/html; charset=utf-8"),
    "/registry.css": ("registry.css", "text/css; charset=utf-8"),
    "/registry.js": ("registry.js", "text/javascript; charset=utf-8"),
    "/operations": ("operations.html", "text/html; charset=utf-8"),
    "/operations.css": ("operations.css", "text/css; charset=utf-8"),
    "/operations.js": ("operations.js", "text/javascript; charset=utf-8"),
}
ACTOR = "demo-operator"
COLUMNS = ("meter_id", "measured_at", "value", "unit", "interval_start")


@dataclass
class Preview:
    store: ResourceStore
    office: object
    prepared: object
    mode: str
    uploaded: bool
    batch_id: str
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


def _registry_card(row):
    return {**row, "kind": row["type"]}


def _registry_payload(payload):
    data = dict(payload)
    kind = data.pop("kind", None)
    if kind is not None:
        if "type" in data and data["type"] != kind:
            raise ValueError("Укажите один тип отделения.")
        data["type"] = kind
    return data


class WebDemo:
    def __init__(self, archive, data_dir=None):
        self.archive = archive
        self.previews = OrderedDict()
        dataset_id = archive.manifest["dataset_id"]
        root = None
        if data_dir is not None:
            manifest = json.dumps(archive.manifest, sort_keys=True).encode()
            dataset_key = hashlib.sha256(manifest).hexdigest()[:24]
            root = Path(data_dir) / dataset_key
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.import_history = ImportHistory(root / "imports") if root is not None else None
        self.registry = OfficeRegistry(root / "registry.sqlite3" if root is not None else ":memory:")
        try:
            self.registry.seed(archive_rows(archive, "offices"), dataset_id)
            self.operations = OperationsStore(root / "operations.sqlite3" if root is not None else ":memory:")
        except Exception:
            self.registry.close()
            raise

    def close(self):
        for preview in self.previews.values():
            preview.store.close()
        self.operations.close()
        self.registry.close()

    @property
    def offices(self):
        cards = []
        for office in self.archive.offices.values():
            row = self.registry.get(office.id)
            if row["status"] != "archived":
                cards.append({"id": office.id, "name": row["name"], "region_id": office.region_id,
                              "timezone": office.timezone})
        return cards

    def registry_list(self, query):
        def first(field, default=""):
            return query.get(field, [default])[0]

        filters = {
            "query": first("query"), "region_id": first("region_id") or None,
            "kind": first("kind") or None, "status": first("status") or None,
            "include_archived": first("include_archived") == "1",
        }
        limit, offset = int(first("limit", "20")), int(first("offset", "0"))
        list_rows = self.registry.list_offices(**filters, limit=limit, offset=offset)
        return {"offices": [_registry_card(row) for row in list_rows],
                "total": self.registry.count_offices(**filters)}

    def office_card(self, office_id):
        return {"office": _registry_card(self.registry.get(office_id)), "history": self.registry.history(office_id)}

    def create_office(self, payload):
        row = self.registry.create(_registry_payload(payload), ACTOR)
        return self.office_card(row["id"])

    def update_office(self, payload):
        row = self.registry.update(
            payload["id"], _registry_payload(payload["changes"]), payload["expected_version"], ACTOR,
        )
        return self.office_card(row["id"])

    def saved_imports(self, office_id):
        self.registry.get(office_id)
        return {"office_id": office_id, "imports": self.import_history.list(office_id) if self.import_history else []}

    def saved_import(self, token):
        if self.import_history is None:
            raise LookupError("История импорта недоступна.")
        return self.import_history.get(token)

    def operations_offices(self):
        offices = []
        offset = 0
        while rows := self.registry.list_offices(limit=100, offset=offset):
            offices.extend({key: row[key] for key in ("id", "name", "region_id", "timezone")} for row in rows)
            offset += len(rows)
        return {"dataset_id": self.archive.manifest["dataset_id"], "offices": offices}

    def _work_office(self, office_id, *, writing=False):
        office = self.registry.get(office_id)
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
        return {"works": rows, "as_of": now, "timezone": office["timezone"]}

    def work_card(self, work_id):
        row = self.operations.get_work(work_id)
        self._work_office(row["office_id"])
        return {"work": row, "history": self.operations.history(work_id)}

    @staticmethod
    def _work_time(value, zone):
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

    def create_work(self, payload):
        office = self._work_office(payload["office_id"], writing=True)
        zone = ZoneInfo(office["timezone"])
        fields = {**payload, "planned_at": self._work_time(payload["planned_at"], zone),
                  "due_at": self._work_time(payload["due_at"], zone)}
        row = self.operations.create_work(fields, ACTOR)
        return self.work_card(row["id"])

    def transition_work(self, payload):
        work_id = payload["id"]
        row = self.operations.get_work(work_id)
        self._work_office(row["office_id"], writing=True)
        self.operations.transition(
            work_id, payload["status"], payload["expected_version"], ACTOR,
            assignee=payload.get("assignee"), note=payload.get("note"),
        )
        return self.work_card(work_id)

    def work_templates(self, query):
        office = self._work_office(query.get("office_id", [""])[0])
        return {"templates": self.operations.list_templates(office_id=office["id"], include_inactive=True)}

    def create_template(self, payload):
        office = self._work_office(payload["office_id"], writing=True)
        template = self.operations.create_template({**payload, "timezone": office["timezone"]}, ACTOR)
        return {"template": template}

    def update_template(self, payload):
        office = self._work_office(payload["office_id"], writing=True)
        allowed = {template["id"] for template in self.operations.list_templates(office_id=office["id"], include_inactive=True)}
        if payload["id"] not in allowed:
            raise LookupError("Шаблон не найден в этом отделении.")
        changes = dict(payload["changes"])
        if "timezone" in changes:
            changes["timezone"] = office["timezone"]
        template = self.operations.update_template(
            payload["id"], changes, payload["expected_version"], ACTOR,
        )
        return {"template": template}

    def generate_work(self, payload):
        office = self._work_office(payload["office_id"], writing=True)
        start, end = self._work_range(payload)
        created = self.operations.generate(start, end, ACTOR, office_id=office["id"])
        return {"created": created, "count": len(created)}

    def _selection(self, payload):
        mode = payload.get("mode")
        if mode not in ("monthly", "hourly"):
            raise ValueError("Выберите месячный или почасовой режим.")
        office_id = payload.get("office_id")
        if not isinstance(office_id, str) or office_id not in self.archive.offices or (
            self.registry.get(office_id)["status"] == "archived"
        ):
            raise ValueError("Выберите отделение из списка.")
        office = self.archive.offices[office_id]
        start, end = (date.fromisoformat(payload[key]) for key in ("start", "end"))
        if not 0 < (end - start).days <= 366:
            raise ValueError("Выберите период положительной длительности до 366 дней.")
        options = {"start": start, "end": end}
        if mode == "monthly":
            options.update(
                resource="electricity",
                reference_start=date.fromisoformat(payload["reference_start"]),
                reference_end=date.fromisoformat(payload["reference_end"]),
                normalize_daily=payload.get("normalize_daily") is True,
            )
        return mode, office, options

    def demo(self, payload):
        mode, office, options = self._selection(payload)
        run = run_monthly if mode == "monthly" else run_hourly
        return run(self.archive, office, **options)

    def preview(self, payload):
        mode, office, options = self._selection(payload)
        uploaded = payload.get("file") is not None
        store = ResourceStore(":memory:")
        try:
            if mode == "monthly":
                prepared = prepare_monthly(store, self.archive, office, **options)
                if not prepared.meter_ids:
                    raise ValueError("Для выбранного ОПС и периода нет основного прибора учёта.")
            else:
                prepared = prepare_hourly(store, self.archive, office, **options, uploaded=uploaded)
            if uploaded:
                content, origin = _upload_csv(payload["file"], office.timezone)
            else:
                content, origin = _sample_csv(prepared.records), "csv"
            batch, result = store.stage_import(content, office_id=office.id, actor=ACTOR, origin=origin)
        except Exception:
            store.close()
            raise

        if len(self.previews) >= MAX_PREVIEWS:
            self.previews.popitem(last=False)[1].store.close()
        token = uuid4().hex
        self.previews[token] = Preview(store, office, prepared, mode, uploaded, batch)
        result.update(
            token=token, source="file" if uploaded else "archive", meters=prepared.meter_ids,
            row_count=len(result["rows"]), issue_count=len(result["issues"]),
        )
        result["rows"] = result["rows"][:30]
        result["issues"] = result["issues"][:100]
        return result

    def sample(self, token):
        preview = self.previews.get(token)
        if preview is None or preview.uploaded:
            raise LookupError("Предпросмотр примера устарел. Откройте его снова.")
        return _sample_csv(preview.prepared.records)

    def confirm(self, payload):
        token = payload.get("token")
        if not isinstance(token, str):
            raise LookupError("Предпросмотр устарел. Загрузите данные ещё раз.")
        if token not in self.previews:
            if self.import_history is not None:
                saved = self.import_history.get(token)
                return {"receipt": {**saved["receipt"], "replayed": True}, "report": saved["report"]}
            raise LookupError("Предпросмотр устарел. Загрузите данные ещё раз.")
        preview = self.previews[token]
        self.previews.move_to_end(token)
        if preview.receipt is not None:
            return {"receipt": {**preview.receipt, "replayed": True}, "report": preview.report}
        if self.registry.get(preview.office.id)["status"] == "archived":
            raise ValueError("Нельзя подтвердить импорт для архивного отделения.")

        receipt = preview.store.confirm_import(
            preview.batch_id, actor=ACTOR, atomic=payload.get("partial") is not True,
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
        summary = {key: receipt[key] for key in ("status", "applied", "issues")}
        if self.import_history is not None:
            self.import_history.save(
                token, preview.office.id, preview.mode, "file" if preview.uploaded else "archive",
                preview.store, summary, report,
            )
        preview.receipt, preview.report = summary, report
        return {"receipt": {**summary, "replayed": False}, "report": report}


class DemoHTTPServer(HTTPServer):
    def __init__(self, address, app):
        self.app = app
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body, content_type, *, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        if attachment is not None:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False, default=_encode, allow_nan=False).encode("utf-8")
        self._send(status, data, "application/json; charset=utf-8")

    def _local_request(self):
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            hosts.update(("127.0.0.1", "localhost"))
        host, origin = self.headers.get("Host"), self.headers.get("Origin")
        return host in hosts and (origin is None or origin == f"http://{host}")

    def do_GET(self):
        if not self._local_request():
            self._json(HTTPStatus.FORBIDDEN, {"error": "Используйте локальный адрес сервера."})
            return
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query, keep_blank_values=True)
        try:
            if path in STATIC_FILES:
                filename, content_type = STATIC_FILES[path]
                self._send(HTTPStatus.OK, (STATIC_ROOT / filename).read_bytes(), content_type)
            elif path == "/api/offices":
                self._json(HTTPStatus.OK, {"dataset_id": self.server.app.archive.manifest["dataset_id"],
                                           "offices": self.server.app.offices})
            elif path == "/api/operations/offices":
                self._json(HTTPStatus.OK, self.server.app.operations_offices())
            elif path == "/api/operations":
                self._json(HTTPStatus.OK, self.server.app.work_list(query))
            elif path == "/api/operations/templates":
                self._json(HTTPStatus.OK, self.server.app.work_templates(query))
            elif path.startswith("/api/operations/"):
                self._json(HTTPStatus.OK, self.server.app.work_card(unquote(path.removeprefix("/api/operations/"))))
            elif path == "/api/registry":
                self._json(HTTPStatus.OK, self.server.app.registry_list(query))
            elif path.startswith("/api/registry/"):
                self._json(HTTPStatus.OK, self.server.app.office_card(unquote(path.removeprefix("/api/registry/"))))
            elif path == "/api/imports":
                office_id = query.get("office_id", [""])[0]
                self._json(HTTPStatus.OK, self.server.app.saved_imports(office_id))
            elif path.startswith("/api/imports/"):
                self._json(HTTPStatus.OK, self.server.app.saved_import(path.removeprefix("/api/imports/")))
            elif path.startswith("/api/sample/"):
                csv_text = self.server.app.sample(path.removeprefix("/api/sample/"))
                self._send(HTTPStatus.OK, csv_text.encode("utf-8"), "text/csv; charset=utf-8",
                           attachment="example-readings.csv")
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Страница не найдена."})
        except KeyError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": f"Нет обязательного параметра: {error.args[0]}."})
        except LookupError as error:
            self._json(HTTPStatus.GONE if path.startswith("/api/sample/") else HTTPStatus.NOT_FOUND,
                       {"error": str(error)})
        except ValueError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})

    def do_POST(self):
        if not self._local_request():
            self._json(HTTPStatus.FORBIDDEN, {"error": "Используйте локальный адрес сервера."})
            return
        commands = {"/api/demo": self.server.app.demo, "/api/preview": self.server.app.preview,
                    "/api/confirm": self.server.app.confirm,
                    "/api/registry/create": self.server.app.create_office,
                    "/api/registry/update": self.server.app.update_office,
                    "/api/operations/create": self.server.app.create_work,
                    "/api/operations/transition": self.server.app.transition_work,
                    "/api/operations/template": self.server.app.create_template,
                    "/api/operations/template/update": self.server.app.update_template,
                    "/api/operations/generate": self.server.app.generate_work}
        if self.path not in commands:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Команда не найдена."})
            return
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
            result = commands[self.path](payload)
        except KeyError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": f"Нет обязательного поля: {error.args[0]}."})
        except (OfficeConflict, WorkConflict) as error:
            self._json(HTTPStatus.CONFLICT, {"error": str(error)})
        except LookupError as error:
            self._json(HTTPStatus.GONE if self.path == "/api/confirm" else HTTPStatus.NOT_FOUND, {"error": str(error)})
        except (TypeError, ValueError, OSError, csv.Error, DecimalException,
                OverflowError, sqlite3.IntegrityError) as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        else:
            self._json(HTTPStatus.OK, result)

    def log_message(self, *_):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--archive", type=Path, default=Path("dataset/pei-demo-2026q3-v1.zip"))
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    parser.add_argument("--data-dir", type=Path, default=data_home / "post-energy-intelligence")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be in the range 0–65535")
    try:
        with DemoArchive(args.archive) as archive:
            app = WebDemo(archive, args.data_dir)
            try:
                with DemoHTTPServer(("127.0.0.1", args.port), app) as server:
                    print(f"http://127.0.0.1:{server.server_port}", flush=True)
                    server.serve_forever()
            finally:
                app.close()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
