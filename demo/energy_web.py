"""Serve the local PEI browser demo on loopback."""

import argparse
import base64
import binascii
import csv
import json
import sqlite3
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from decimal import DecimalException
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from backend.analytics.archive import DemoArchive
from backend.resources.file_import import normalize_readings_file
from backend.resources.repository import ResourceStore, utc_text
from demo.energy_workflow import _encode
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


class WebDemo:
    def __init__(self, archive):
        self.archive = archive
        self.previews = OrderedDict()
        self.offices = [
            {key: row[key] for key in ("id", "name", "region_id", "timezone")}
            for row in archive_rows(archive, "offices")
        ]

    def close(self):
        for preview in self.previews.values():
            preview.store.close()

    def _selection(self, payload):
        mode = payload.get("mode")
        if mode not in ("monthly", "hourly"):
            raise ValueError("Выберите месячный или почасовой режим.")
        office_id = payload.get("office_id")
        if office_id not in self.archive.offices:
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
        if not isinstance(token, str) or token not in self.previews:
            raise LookupError("Предпросмотр устарел. Загрузите данные ещё раз.")
        preview = self.previews[token]
        self.previews.move_to_end(token)
        if preview.receipt is not None:
            return {"receipt": {**preview.receipt, "replayed": True}, "report": preview.report}

        receipt = preview.store.confirm_import(
            preview.batch_id, actor=ACTOR, atomic=payload.get("partial") is not True,
        )
        if receipt["status"] == "blocked":
            return {"receipt": {"status": "blocked", "applied": 0, "issues": receipt["issues"][:100],
                                "replayed": False}, "report": None}

        metadata = {"batch_id": preview.batch_id, "applied_rows": receipt["applied"], "status": receipt["status"]}
        render = report_monthly if preview.mode == "monthly" else report_hourly
        preview.report = render(
            preview.store, self.archive, preview.office, preview.prepared,
            imported=metadata, uploaded=preview.uploaded,
        )
        preview.receipt = {key: receipt[key] for key in ("status", "applied", "issues")}
        return {"receipt": {**preview.receipt, "replayed": False}, "report": preview.report}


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
        if self.path in STATIC_FILES:
            filename, content_type = STATIC_FILES[self.path]
            self._send(HTTPStatus.OK, (STATIC_ROOT / filename).read_bytes(), content_type)
        elif self.path == "/api/offices":
            self._json(HTTPStatus.OK, {"dataset_id": self.server.app.archive.manifest["dataset_id"],
                                       "offices": self.server.app.offices})
        elif self.path.startswith("/api/sample/"):
            try:
                csv_text = self.server.app.sample(self.path.removeprefix("/api/sample/"))
            except LookupError as error:
                self._json(HTTPStatus.GONE, {"error": str(error)})
            else:
                self._send(HTTPStatus.OK, csv_text.encode("utf-8"), "text/csv; charset=utf-8",
                           attachment="example-readings.csv")
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Страница не найдена."})

    def do_POST(self):
        if not self._local_request():
            self._json(HTTPStatus.FORBIDDEN, {"error": "Используйте локальный адрес сервера."})
            return
        commands = {"/api/demo": self.server.app.demo, "/api/preview": self.server.app.preview,
                    "/api/confirm": self.server.app.confirm}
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
        except LookupError as error:
            self._json(HTTPStatus.GONE, {"error": str(error)})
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
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be in the range 0–65535")
    try:
        with DemoArchive(args.archive) as archive:
            app = WebDemo(archive)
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
