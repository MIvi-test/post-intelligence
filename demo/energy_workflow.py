"""Run the integrated readings, billing, analytics and recommendation demo."""

import argparse
import csv
import json
from dataclasses import asdict, is_dataclass
from datetime import date
from decimal import Decimal, DecimalException
from pathlib import Path
from zipfile import BadZipFile
from zoneinfo import ZoneInfoNotFoundError

from backend.analytics.archive import DemoArchive
from demo.workflow_hourly import run_hourly
from demo.workflow_monthly import run_monthly


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("dataset/pei-demo-2026q3-v1.zip"))
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("monthly", "hourly"):
        command = commands.add_parser(mode)
        command.add_argument("start", type=date.fromisoformat, help="inclusive local date")
        command.add_argument("end", type=date.fromisoformat, help="exclusive local date")
        command.add_argument("--office-id", default="DEMO-OPS-0012")
        if mode == "monthly":
            command.add_argument("reference_start", type=date.fromisoformat)
            command.add_argument("reference_end", type=date.fromisoformat)
            command.add_argument("--resource", default="electricity")
            command.add_argument("--normalize-daily", action="store_true")
    return parser


def _encode(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"unsupported output type: {type(value).__name__}")


def main():
    parser = _parser()
    options = parser.parse_args()
    try:
        with DemoArchive(options.archive) as archive:
            office, = archive.select_offices(office_id=options.office_id)
            if options.mode == "monthly":
                report = run_monthly(
                    archive, office, resource=options.resource, start=options.start, end=options.end,
                    reference_start=options.reference_start, reference_end=options.reference_end,
                    normalize_daily=options.normalize_daily,
                )
            else:
                report = run_hourly(archive, office, start=options.start, end=options.end)
        print(json.dumps(report, default=_encode, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, BadZipFile, csv.Error,
            DecimalException, OverflowError, ZoneInfoNotFoundError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
