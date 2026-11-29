"""Read CSV or a worksheet into the normalized readings preview format."""

import csv
import posixpath
import re
from collections.abc import Iterator, Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from typing import TextIO
from urllib.parse import unquote
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


FIELDS = ("meter_id", "measured_at", "value", "unit")
RAW_FIELDS = ("measured_at", "value", "unit")
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_ROWS = 100_001
MAX_COLUMNS = 16_384
EXCEL_ESCAPE = re.compile(r"_x([0-9a-fA-F]{4})_")


def _csv_rows(path: Path, delimiter: str) -> Iterator[tuple[int, list[str]]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        for row in reader:
            yield reader.line_num, row


def _xml(archive: ZipFile, name: str, tag: str):
    info = archive.getinfo(name)
    if info.file_size > MAX_FILE_BYTES:
        raise ValueError(f"XLSX part exceeds the size limit: {name}")
    data = archive.read(info)
    # Reject DTDs before parsing, including in UTF-16 or UTF-32 XML.
    if b"<!DOCTYPE" in data.replace(b"\x00", b""):
        raise ValueError("XLSX XML document types are unsupported")
    root = ElementTree.fromstring(data)
    if root.tag.rsplit("}", 1)[-1] != tag:
        raise ValueError(f"unexpected XLSX XML root in {name}")
    return root


def _part(target: str) -> str:
    target = unquote(target)
    if target.startswith("//") or any(char in target for char in "\\:?#"):
        raise ValueError("invalid XLSX relationship target")
    path = posixpath.normpath(target[1:] if target.startswith("/") else f"xl/{target}")
    if not path.startswith("xl/"):
        raise ValueError("XLSX relationship is outside the workbook")
    return path


def _decode_excel_text(value: str) -> str:
    if EXCEL_ESCAPE.search(value) is None:
        return value
    decoded = EXCEL_ESCAPE.sub(lambda match: chr(int(match[1], 16)), value)
    return decoded.encode("utf-16-le", errors="surrogatepass").decode(
        "utf-16-le", errors="replace"
    )


def _text(item) -> str:
    plain = item.find("{*}t")
    if plain is not None:
        return _decode_excel_text(plain.text or "")
    return "".join(
        _decode_excel_text(part.text or "") for part in item.findall("{*}r/{*}t")
    )


def _cell_value(cell, shared: list[str]) -> tuple[str, bool] | ValueError:
    if cell.find("{*}f") is not None:
        return ValueError("formula cells must be replaced with values")
    kind = cell.get("t", "n")
    if kind == "inlineStr":
        item = cell.find("{*}is")
        return (_text(item) if item is not None else ""), False
    value = cell.findtext("{*}v", "")
    if not value:
        return "", False
    if kind == "s":
        if not value.isascii() or not value.isdigit() or len(value) > 10:
            return ValueError("invalid XLSX shared string index")
        index = int(value)
        if index >= len(shared):
            return ValueError("invalid XLSX shared string index")
        return shared[index], False
    if kind not in {"n", "str", "d"}:
        return ValueError("unsupported XLSX cell type in mapped column")
    return (_decode_excel_text(value) if kind == "str" else value), kind == "n"


def _sheet_rows(sheet, shared: list[str]):
    previous_line = 0
    for raw_row in sheet.findall("{*}sheetData/{*}row"):
        line = int(raw_row.get("r", str(previous_line + 1)))
        if not previous_line < line <= MAX_ROWS:
            raise ValueError("XLSX worksheet has invalid row numbers or exceeds the row limit")
        values = {}
        column = 0
        seen = set()
        for cell in raw_row.findall("{*}c"):
            reference = cell.get("r")
            if reference:
                match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", reference)
                if match is None or int(match[2]) != line:
                    raise ValueError("invalid XLSX cell reference")
                column = 0
                for letter in match[1]:
                    column = column * 26 + (ord(letter) - ord("A") + 1)
            else:
                column += 1
            if column > MAX_COLUMNS or column in seen:
                raise ValueError("XLSX worksheet has invalid columns")
            seen.add(column)
            value = _cell_value(cell, shared)
            if value != ("", False):
                values[column] = value
        previous_line = line
        yield line, values


def _xlsx_rows(path: Path, sheet_name: str | None):
    with ZipFile(path) as archive:
        entries = archive.infolist()
        names = {entry.filename for entry in entries}
        if len(entries) > 1024 or len(names) != len(entries):
            raise ValueError("XLSX archive has too many or duplicate parts")
        if sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("XLSX archive exceeds the expanded size limit")

        workbook = _xml(archive, "xl/workbook.xml", "workbook")
        properties = workbook.find("{*}workbookPr")
        date_1904 = properties is not None and properties.get("date1904") in {"1", "true"}

        package_rels = _xml(archive, "xl/_rels/workbook.xml.rels", "Relationships")
        relationships = {
            entry.get("Id"): entry for entry in package_rels.findall("{*}Relationship")
            if entry.get("TargetMode", "Internal") == "Internal"
        }
        sheets = workbook.findall("{*}sheets/{*}sheet")
        for sheet in sheets:
            if sheet_name is not None and sheet.get("name") != sheet_name:
                continue
            relationship_id = next((value for key, value in sheet.attrib.items() if
                                    key.endswith("}id")), None)
            part = relationships.get(relationship_id)
            if part is not None and part.get("Type", "").endswith("/worksheet"):
                worksheet = _xml(archive, _part(part.attrib["Target"]), "worksheet")
                break
        else:
            raise ValueError("requested XLSX worksheet not found")

        shared = []
        for part in relationships.values():
            if part.get("Type", "").endswith("/sharedStrings"):
                root = _xml(archive, _part(part.attrib["Target"]), "sst")
                shared = [_text(item) for item in root.findall("{*}si")]
                break
        for line, values in _sheet_rows(worksheet, shared):
            yield line, values, date_1904


def _excel_date(raw: str, date_1904: bool) -> datetime:
    serial = Decimal(raw)
    max_day = 2_957_003 if date_1904 else 2_958_465
    if not serial.is_finite() or not 0 <= serial < max_day + 1:
        raise ValueError("Excel date serial is outside the supported range")
    if date_1904:
        epoch = datetime(1904, 1, 1)
    else:
        if 60 <= serial < 61:
            raise ValueError("Excel serial 60 is not a calendar date")
        epoch = datetime(1899, 12, 31)
        if serial >= 61:
            serial -= 1
    micros = round(serial * 86_400_000_000)
    return epoch + timedelta(microseconds=micros)


def _timestamp(value: tuple[str, bool], date_format: str | None, zone: ZoneInfo | None,
               date_1904: bool) -> str:
    raw, numeric = value
    if numeric:
        instant = _excel_date(raw, date_1904)
    elif date_format:
        instant = datetime.strptime(raw, date_format)
    else:
        instant = datetime.fromisoformat(raw)
    if instant.utcoffset() is None:
        if zone is None:
            raise ValueError("local measurement time requires an explicit time zone")
        candidates = set()
        for fold in (0, 1):
            as_utc = instant.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
            if as_utc.astimezone(zone).replace(tzinfo=None) == instant:
                candidates.add(as_utc)
        if len(candidates) != 1:
            raise ValueError("local measurement time is ambiguous or nonexistent")
        instant = candidates.pop()
    return instant.astimezone(timezone.utc).isoformat()


def _field_map(
    columns: Mapping[str, str] | None, office_code: str | None
) -> dict[str, str]:
    configured = dict(columns or {})
    unknown = configured.keys() - {*FIELDS, "office_code", "interval_start"}
    if unknown:
        raise ValueError(f"unknown mapped fields: {', '.join(sorted(unknown))}")
    mapping = {field: configured.get(field, field) for field in FIELDS}
    if "interval_start" in configured:
        mapping["interval_start"] = configured["interval_start"]
    if office_code is not None:
        mapping["office_code"] = configured.get("office_code", "office_code")
    if any(not name.strip() for name in mapping.values()):
        raise ValueError("mapped source headers must be nonempty")
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("mapped source headers must be unique")
    return mapping


def normalize_readings_file(
    path: Path,
    *,
    columns: Mapping[str, str] | None = None,
    delimiter: str = ",",
    decimal_separator: str = ".",
    date_format: str | None = None,
    timezone_name: str | None = None,
    sheet: str | None = None,
    office_code: str | None = None,
) -> TextIO:
    """Map file columns to reading fields, preserving source line numbers.

    The mapping is normalized field name to source header. A supplied office code
    requires a matching office_code field. Row problems are kept in format_error.
    A standard interval_start header is detected automatically. Alternate names can
    be mapped explicitly. Raw timestamps, amount and unit are retained.
    """
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("input file exceeds the size limit")
    if decimal_separator not in {".", ","}:
        raise ValueError("decimal separator must be '.' or ','")
    if len(delimiter) != 1 or delimiter == '"' or (
        delimiter != "\t" and not delimiter.isprintable()
    ):
        raise ValueError("CSV delimiter must be one printable character or a tab")
    mapping = _field_map(columns, office_code)
    try:
        zone = ZoneInfo(timezone_name) if timezone_name is not None else None
    except ZoneInfoNotFoundError as error:
        raise ValueError(f"unknown time zone: {timezone_name}") from error
    separators = {separator: re.compile(
        r"[+-]?(?:[0-9]+(?:" + re.escape(separator) + r"[0-9]*)?|"
        + re.escape(separator) + r"[0-9]+)(?:[eE][+-]?[0-9]+)?"
    ) for separator in {".", decimal_separator}}

    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        source = _xlsx_rows(path, sheet)
    elif suffix == ".csv":
        if sheet is not None:
            raise ValueError("sheet selection requires XLSX input")
        source = ((line, dict(enumerate(((value, False) for value in cells), 1)), False)
                  for line, cells in _csv_rows(path, delimiter))
    else:
        raise ValueError("import file must have .csv or .xlsx extension")

    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    selected = None
    output_line = 0
    expected_columns = None
    raw_names = (*RAW_FIELDS, "interval_start")
    try:
        for line, cells, date_1904 in source:
            if line > MAX_ROWS or len(cells) > MAX_COLUMNS:
                raise ValueError("input exceeds the row or column limit")
            if not cells or all(cell == ("", False) for cell in cells.values()):
                continue
            if selected is None:
                headers = {}
                for position, cell in cells.items():
                    if isinstance(cell, ValueError):
                        raise ValueError(f"line {line}: invalid header cell: {cell}")
                    name = cell[0].strip()
                    if name in headers and (name in mapping.values() or name == "interval_start"):
                        raise ValueError(f"duplicate source header: {name}")
                    headers[name] = position
                missing = set(mapping.values()) - headers.keys()
                if missing:
                    raise ValueError(f"missing source headers: {', '.join(sorted(missing))}")
                selected = {field: headers[name] for field, name in mapping.items()}
                if "interval_start" not in selected and "interval_start" in headers:
                    if headers["interval_start"] in selected.values():
                        raise ValueError("interval_start header is already mapped to another field")
                    selected["interval_start"] = headers["interval_start"]
                expected_columns = len(cells)
                writer.writerow((*FIELDS, "interval_start", "format_error",
                                 *(f"raw_{field}" for field in raw_names)))
                output_line = 1
                continue

            output.write("\n" * (line - output_line - 1))
            output_line = line

            raw_fields = []
            for field in raw_names:
                cell = cells.get(selected.get(field))
                value = cell[0] if isinstance(cell, tuple) else ""
                raw_fields.append(value if "\r" not in value and "\n" not in value else "")

            try:
                if suffix == ".csv" and len(cells) != expected_columns:
                    raise ValueError("unexpected number of columns")
                values = {}
                for field, position in selected.items():
                    cell = cells.get(position, ("", False))
                    if isinstance(cell, ValueError):
                        raise ValueError(f"{field}: {cell}")
                    raw, numeric = cell
                    if "\r" in raw or "\n" in raw:
                        raise ValueError(f"{field}: multiline values are unsupported")
                    values[field] = raw.strip(), numeric
                if office_code is not None and values["office_code"][0] != office_code:
                    raise ValueError("office code does not match import scope")
                amount, numeric = values["value"]
                separator = "." if numeric else decimal_separator
                if not separators[separator].fullmatch(amount):
                    raise ValueError("invalid numeric value for configured decimal separator")
                instant = _timestamp(values["measured_at"], date_format, zone, date_1904)
                left = values.get("interval_start", ("", False))
                interval_start = _timestamp(left, date_format, zone, date_1904) if left[0] else ""
                writer.writerow((values["meter_id"][0], instant, amount.replace(separator, "."),
                                 values["unit"][0], interval_start, "", *raw_fields))
            except (ValueError, InvalidOperation, OverflowError) as error:
                writer.writerow(("", "", "", "", "", str(error), *raw_fields))
    except (BadZipFile, ElementTree.ParseError, KeyError, RuntimeError) as error:
        raise ValueError("invalid or unsupported XLSX workbook") from error

    if selected is None:
        raise ValueError("import file has no header")
    output.seek(0)
    return output
