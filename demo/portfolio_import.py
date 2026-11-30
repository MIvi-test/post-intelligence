"""Bounded portfolio import with explicit mapping and transactional deduplication."""
import base64
import binascii
import csv
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from backend.database import write_transaction
from backend.resources.file_import import _xlsx_rows

FIELDS = ("external_id", "office_code", "title", "resource", "capex_rub", "annual_net_savings_rub")


def read_file(upload):
    if not isinstance(upload, dict) or not isinstance(upload.get("name"), str):
        raise ValueError("Выберите файл CSV или XLSX.")
    try:
        raw = base64.b64decode(upload.get("content_base64", ""), validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("Не удалось прочитать файл.") from error
    if not raw or len(raw) > 1024 * 1024:
        raise ValueError("Размер файла должен быть от 1 байта до 1 МБ.")
    suffix = Path(upload["name"]).suffix.lower()
    if suffix == ".csv":
        try:
            source = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
            rows = [(i, row) for i, row in enumerate(source, 1)]
        except (UnicodeError, csv.Error) as error:
            raise ValueError("CSV должен быть в UTF-8 с разделителем запятая.") from error
    elif suffix == ".xlsx":
        try:
            with TemporaryDirectory() as folder:
                path = Path(folder) / "upload.xlsx"
                path.write_bytes(raw)
                rows = []
                for line, cells, _ in _xlsx_rows(path, None):
                    if len(cells) > 100 or (cells and max(cells) > 100):
                        raise ValueError("Не более 100 колонок.")
                    row = []
                    for column in range(1, max(cells, default=0) + 1):
                        cell = cells.get(column, ("", False))
                        if isinstance(cell, ValueError):
                            raise ValueError(f"Строка {line}, колонка {column}: формулы не поддерживаются.")
                        row.append(cell[0])
                    rows.append((line, row))
                    if len(rows) > 1001:
                        raise ValueError("Не более 1000 строк данных.")
        except (ValueError, KeyError, OSError, BadZipFile) as error:
            raise ValueError(f"Не удалось прочитать XLSX: {error}") from error
    else:
        raise ValueError("Выберите файл CSV или XLSX.")
    if not rows or len(rows) > 1001 or len(rows[0][1]) > 100:
        raise ValueError("Файл пуст или превышает ограничение 1000 строк и 100 колонок.")
    headers = [str(x).strip() for x in rows[0][1]]
    if not headers or any(not x for x in headers) or len(set(headers)) != len(headers):
        raise ValueError("Заголовки должны быть заполнены и уникальны.")
    return headers, rows[1:]


def amount(value, *, signed=False):
    try:
        n = Decimal(value)
        if not n.is_finite() or abs(n) > 1_000_000_000 or (not signed and n < 0) or n != n.quantize(Decimal("0.01")):
            raise ValueError
    except (InvalidOperation, ValueError):
        raise ValueError("Сумма должна быть до 1 млрд ₽ с точностью до копеек.") from None
    return str(n.quantize(Decimal("0.01")))


def preview(connection, owner, offices, payload):
    headers, source = read_file(payload.get("file"))
    mapping = payload.get("mapping")
    if mapping is None:
        return {"headers": headers, "rows": [], "ready": False}
    if not isinstance(mapping, dict) or set(mapping) != set(FIELDS) or any(v not in headers for v in mapping.values()) or len(set(mapping.values())) != len(FIELDS):
        raise ValueError("Сопоставьте каждое поле с отдельной колонкой файла.")
    indices = {field: headers.index(mapping[field]) for field in FIELDS}
    by_code = {row["code"]: row for row in offices}
    existing = {row["external_id"]: row for row in connection.execute("""SELECT external_id, office_id, title, resource, capex_rub, annual_net_savings_rub
        FROM portfolio_import_id WHERE owner = %s""", (owner,)).fetchall()}
    result, seen = [], set()
    for line, cells in source:
        if not any(str(v).strip() for v in cells):
            continue
        values = {key: str(cells[index]).strip() if index < len(cells) else "" for key, index in indices.items()}
        errors = {}
        ext, code = values["external_id"], values["office_code"]
        if not ext or len(ext) > 120: errors["external_id"] = "Укажите внешний ID до 120 символов."
        elif ext in seen: errors["external_id"] = "Внешний ID повторяется в файле."
        seen.add(ext)
        office = by_code.get(code)
        if not office: errors["office_code"] = "ОПС недоступно или код неизвестен."
        if not values["title"] or len(values["title"]) > 160: errors["title"] = "Укажите название до 160 символов."
        if values["resource"] not in ("heat", "electricity", "water") or (office and values["resource"] not in office["resources"]): errors["resource"] = "Ресурс недоступен для этого ОПС."
        for field in ("capex_rub", "annual_net_savings_rub"):
            try: values[field] = amount(values[field], signed=field == "annual_net_savings_rub")
            except ValueError as error: errors[field] = str(error)
        if office: values["office_id"] = office["id"]
        state = "error" if errors else "new"
        if not errors and ext in existing:
            old = existing[ext]
            state = "unchanged" if all(str(old[k]) == values[k] for k in ("office_id", "title", "resource", "capex_rub", "annual_net_savings_rub")) else "conflict"
        result.append({"line": line, "values": values, "errors": errors, "state": state})
    return {"headers": headers, "rows": result, "ready": bool(result) and all(r["state"] in ("new", "unchanged") for r in result)}


def import_measures(database, owner, offices, payload, confirm=False):
    with database.connect() as connection, write_transaction(connection):
        connection.execute("""CREATE TABLE IF NOT EXISTS portfolio_import_id (
            owner text NOT NULL, external_id text NOT NULL, measure_id bigint NOT NULL REFERENCES portfolio_measure(id),
            office_id text NOT NULL, title text NOT NULL, resource text NOT NULL, capex_rub numeric(14,2) NOT NULL,
            annual_net_savings_rub numeric(14,2) NOT NULL, PRIMARY KEY(owner, external_id))""")
        if confirm:
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("portfolio-import:" + owner,))
        result = preview(connection, owner, offices, payload)
        if confirm:
            if not result["ready"]: raise ValueError("Импорт не выполнен: устраните ошибки и конфликты, затем повторите предпросмотр.")
            for row in result["rows"]:
                if row["state"] != "new": continue
                v = row["values"]
                measure = connection.execute("""INSERT INTO portfolio_measure (owner, office_id, title, resource, capex_rub, annual_net_savings_rub)
                    VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""", (owner, v["office_id"], v["title"], v["resource"], v["capex_rub"], v["annual_net_savings_rub"])).fetchone()
                connection.execute("INSERT INTO portfolio_import_id VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", (owner, v["external_id"], measure["id"], v["office_id"], v["title"], v["resource"], v["capex_rub"], v["annual_net_savings_rub"]))
            result["imported"] = sum(r["state"] == "new" for r in result["rows"])
        return result
