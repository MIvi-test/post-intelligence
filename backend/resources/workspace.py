"""Run the resource-accounting workflow against a PostgreSQL schema."""

import argparse
import csv
import json
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zipfile import BadZipFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.database import Database, DatabaseError
from backend.resources.accounting import Meter, Reading
from backend.resources.billing import TariffVersion
from backend.resources.file_export import write_charge_xlsx
from backend.resources.file_import import normalize_readings_file
from backend.resources.repository import RegisteredMeter, ResourceStore
from backend.resources.service import calculate_charges, register_tariff, write_charge_csv


def _date(value, time_zone=None):
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None and time_zone is not None:
        zone = ZoneInfo(time_zone)
        candidates = set()
        for fold in (0, 1):
            as_utc = result.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
            if as_utc.astimezone(zone).replace(tzinfo=None) == result:
                candidates.add(as_utc)
        if len(candidates) != 1:
            raise ValueError("local time is ambiguous or nonexistent; provide an offset")
        result = candidates.pop()
    return result


def _json_file(path):
    with path.open(encoding="utf-8") as source:
        payload = json.load(source, parse_float=Decimal)
    if not isinstance(payload, dict):
        raise ValueError("input JSON must be an object")
    return payload


def _registered_meter(path):
    source = _json_file(path)
    props = {key: source.pop(key) for key in ("serial", "kind", "parent_id", "include_in_total",
                                              "verification_due") if key in source}
    if "installed_at" in source:
        source["installed_at"] = _date(source["installed_at"])
    if source.get("removed_at") is not None:
        source["removed_at"] = _date(source["removed_at"])
    for key in ("multiplier", "rollover_modulus"):
        if source.get(key) is not None:
            source[key] = Decimal(source[key])
    return RegisteredMeter(Meter(**source), **props)


def _meter_command(store, args):
    entry = _registered_meter(args.file)
    if args.command == "replace-meter":
        store.replace_meter(args.previous_id, entry)
    else:
        store.register_meter(entry)
    return {"meter_id": entry.meter.id}


def _reading_command(store, args):
    data = _json_file(args.file)
    options = {key: data.pop(key) for key in ("author", "origin", "status", "evidence",
                                              "replaces_id", "interval_start", "idempotency_key") if key in data}
    if options.get("interval_start") is not None:
        options["interval_start"] = _date(options["interval_start"])
    data["measured_at"] = _date(data["measured_at"])
    data["value"] = Decimal(data["value"])
    return {"reading_id": store.submit_reading(Reading(**data), **options)}


def _transition_command(store, args):
    store.transition_reading(args.reading_id, args.status, args.actor)
    return {"reading_id": args.reading_id, "status": args.status}


def _import_command(store, args):
    columns = {}
    for column in args.column:
        key, separator, name = column.partition("=")
        if not separator or not key or not name or key in columns:
            raise ValueError("column mapping must use unique TARGET=HEADER pairs")
        columns[key] = name
    with normalize_readings_file(
        args.file, columns=columns or None, delimiter=args.delimiter,
        decimal_separator=args.decimal_separator, date_format=args.date_format,
        timezone_name=args.timezone, sheet=args.sheet,
        office_code=args.office_code,
    ) as normalized:
        key, preview = store.stage_import(
            normalized.read(), office_id=args.office_id, actor=args.actor,
            origin=args.file.suffix.lower().lstrip("."), max_increase=args.max_increase,
        )
    return {"batch_id": key, **preview}


def _tariff_command(store, args):
    data = _json_file(args.file)
    data["start"] = _date(data["start"])
    data["end"] = _date(data["end"])
    data["rate"] = Decimal(data["rate"])
    tariff = TariffVersion(version=1, **data)
    return {"tariff_id": tariff.id, "version": register_tariff(store, tariff)}


def _calculate_command(store, args):
    return calculate_charges(
        store, office_id=args.office_id, start=_date(args.start, args.timezone),
        end=_date(args.end, args.timezone), region_id=args.region_id,
        category=args.category, band=args.band, timezone_name=args.timezone,
    )


def _show_command(store, args):
    result = store.get_calculation(args.calculation_id)
    if args.output is None:
        return result
    match args.output.suffix.lower():
        case ".csv":
            with args.output.open("w", encoding="utf-8-sig", newline="") as file:
                write_charge_csv(result, file)
        case ".xlsx":
            write_charge_xlsx(result, args.output)
        case _:
            raise ValueError("output file must use .csv or .xlsx")
    return {"calculation_id": args.calculation_id, "output": str(args.output)}


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schema", help="PostgreSQL schema (connects using PEI_DATABASE_URL)")
    commands = parser.add_subparsers(dest="command", required=True)
    for action, handler in (("register-meter", _meter_command), ("replace-meter", _meter_command),
                            ("reading", _reading_command), ("tariff", _tariff_command)):
        command = commands.add_parser(action)
        if action == "replace-meter":
            command.add_argument("previous_id")
        command.add_argument("file", type=Path, help="JSON input")
        command.set_defaults(handler=handler)

    command = commands.add_parser("readings")
    command.add_argument("meter_id")
    command.set_defaults(handler=lambda store, args: store.readings(args.meter_id))
    command = commands.add_parser("reading-history")
    command.add_argument("reading_id")
    command.set_defaults(handler=lambda store, args: store.reading_history(args.reading_id))
    command = commands.add_parser("transition")
    command.add_argument("reading_id")
    command.add_argument("status", choices=("under_review", "confirmed", "rejected"))
    command.add_argument("--actor", required=True)
    command.set_defaults(handler=_transition_command)

    command = commands.add_parser("import-preview")
    command.add_argument("office_id")
    command.add_argument("file", type=Path)
    command.add_argument("--actor", required=True)
    command.add_argument("--column", action="append", default=[], metavar="TARGET=HEADER")
    command.add_argument("--delimiter", default=",")
    command.add_argument("--decimal-separator", default=".")
    command.add_argument("--date-format")
    command.add_argument("--timezone")
    command.add_argument("--sheet")
    command.add_argument("--office-code")
    command.add_argument("--max-increase", type=Decimal)
    command.set_defaults(handler=_import_command)
    command = commands.add_parser("import-confirm")
    command.add_argument("batch_id")
    command.add_argument("--actor", required=True)
    command.add_argument("--partial", action="store_true")
    command.set_defaults(handler=lambda store, args: store.confirm_import(
        args.batch_id, actor=args.actor, atomic=not args.partial,
    ))

    commands.add_parser("tariff-history").set_defaults(handler=lambda store, _: store.tariff_versions())
    command = commands.add_parser("calculate")
    command.add_argument("office_id")
    command.add_argument("start")
    command.add_argument("end")
    command.add_argument("--timezone")
    command.add_argument("--region-id")
    command.add_argument("--category")
    command.add_argument("--band")
    command.set_defaults(handler=_calculate_command)
    command = commands.add_parser("calculation")
    command.add_argument("calculation_id")
    command.add_argument("--output", type=Path)
    command.set_defaults(handler=_show_command)
    return parser


def main():
    parser = _parser()
    args = parser.parse_args()
    try:
        with closing(ResourceStore(Database(schema=args.schema))) as store:
            result = args.handler(store, args)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (BadZipFile, OSError, KeyError, ValueError, TypeError, InvalidOperation, csv.Error,
            DatabaseError, ZoneInfoNotFoundError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
