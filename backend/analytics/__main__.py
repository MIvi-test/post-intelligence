"""Explore energy metrics, comparisons and anomalies from the PEI demo ZIP."""

import argparse
import csv
import json
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from pathlib import Path
from zipfile import BadZipFile
from zoneinfo import ZoneInfoNotFoundError

from backend.analytics.anomalies import AnomalyPolicy, analyze_anomalies
from backend.analytics.archive import DemoArchive
from backend.analytics.metrics import benchmark, compare_periods, summarize
from backend.analytics.night import detect_night_overuse
from backend.analytics.validation import validate_detectors


def _args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="evaluate detector results against labeled synthetic scenarios")
    validate.add_argument("--control-year", type=int, help="evaluate clean controls in this year instead of the latest year")
    for name in ("summary", "compare", "peer", "anomalies", "night"):
        command = commands.add_parser(name)
        command.add_argument("start", type=date.fromisoformat, help="inclusive local date YYYY-MM-DD")
        command.add_argument("end", type=date.fromisoformat, help="exclusive local date YYYY-MM-DD")
        if name != "night":
            command.add_argument("--resource", default="electricity")
        if name in ("summary", "compare", "peer"):
            command.add_argument("--region-id")
            command.add_argument("--group-id")
        command.add_argument("--office-id", required=name in ("peer", "anomalies", "night"))

        if name == "compare":
            command.add_argument("--reference", choices=("previous", "year-ago"), default="previous")
            command.add_argument("--reference-start", type=date.fromisoformat)
            command.add_argument("--reference-end", type=date.fromisoformat)
            command.add_argument("--normalize-daily", action="store_true")

        if name == "peer":
            command.add_argument("--metric", choices=("per_square_meter", "per_visitor", "per_open_hour"),
                                 default="per_square_meter")
            command.add_argument("--minimum-size", type=int, default=5)
            command.add_argument("--area-tolerance", type=Decimal, default=Decimal("0.30"))
            command.add_argument("--same-climate", action="store_true")
            command.add_argument("--same-heating", action=argparse.BooleanOptionalAction, default=True)
            command.add_argument("--same-kind", action=argparse.BooleanOptionalAction, default=True)

        if name == "anomalies":
            defaults = AnomalyPolicy()
            command.add_argument("--relative-threshold", type=Decimal, default=defaults.relative_threshold)
            command.add_argument("--absolute-threshold", type=Decimal, default=defaults.absolute_threshold)
            command.add_argument("--cost-threshold", type=Decimal, default=defaults.cost_threshold)
            command.add_argument("--consecutive-days", type=int, default=defaults.consecutive_days)
    return parser


def _previous_year(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        if day.month == 2 and day.day == 29:
            return day.replace(year=day.year - 1, day=28)
        raise


def _reference(args):
    if args.reference_start is not None and args.reference_end is not None:
        if args.reference_start >= args.reference_end:
            raise ValueError("reference period must have positive duration")
        return args.reference_start, args.reference_end
    if args.reference_start is not None or args.reference_end is not None:
        raise ValueError("provide both reference bounds")
    if args.reference == "year-ago":
        left, right = _previous_year(args.start), _previous_year(args.end)
        if left == right:
            right = left + (args.end - args.start)
        return left, right
    return args.start - (args.end - args.start), args.start


def _to_json(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"unsupported JSON result type: {type(value).__name__}")


def _usage_report(archive, args):
    office_id = args.office_id if args.command != "peer" else None
    offices = archive.select_offices(office_id=office_id, region_id=args.region_id, group_id=args.group_id)
    applicable = archive.applicable(args.resource, offices)
    period = {"resource": args.resource, "start": args.start, "end": args.end,
              "applicable_office_ids": applicable}
    if args.command == "compare":
        reference_start, reference_end = _reference(args)
        observations = archive.daily(
            args.resource, offices, min(args.start, reference_start), max(args.end, reference_end),
        )
        return compare_periods(
            observations, offices, **period, reference_start=reference_start, reference_end=reference_end,
            normalize_daily=args.normalize_daily,
        )
    observations = archive.daily(args.resource, offices, args.start, args.end)
    if args.command == "peer":
        return benchmark(
            observations, offices, **period, office_id=args.office_id, metric=args.metric,
            area_tolerance=args.area_tolerance, same_kind=args.same_kind, same_heating=args.same_heating,
            same_climate=args.same_climate, minimum_size=args.minimum_size,
        )
    return summarize(observations, offices, **period)


def evaluate(archive: DemoArchive, args):
    if args.command == "validate":
        return {"analysis": args.command, "source": archive.evidence(),
                "result": validate_detectors(archive, control_year=args.control_year)}
    if args.start >= args.end:
        raise ValueError("period must have positive duration")
    if args.command == "night":
        office, = archive.select_offices(office_id=args.office_id)
        lookback = 42
        observations = archive.hourly(office, args.start - timedelta(days=lookback), args.end)
        result = detect_night_overuse(
            observations, office_id=office.id, timezone_name=office.timezone,
            start=args.start, end=args.end, lookback_days=lookback,
        )
    elif args.command == "anomalies":
        offices = archive.select_offices(office_id=args.office_id)
        policy = AnomalyPolicy(
            relative_threshold=args.relative_threshold, absolute_threshold=args.absolute_threshold,
            cost_threshold=args.cost_threshold, consecutive_days=args.consecutive_days,
        )
        if not archive.applicable(args.resource, offices):
            result = {"status": "unavailable", "reason": "resource is not applicable for this office",
                      "office_id": args.office_id, "resource": args.resource}
        else:
            observations = archive.daily(
                args.resource, offices, args.start - timedelta(days=policy.max_history_days), args.end,
            )
            result = analyze_anomalies(observations, args.start, args.end, policy=policy)
    else:
        result = _usage_report(archive, args)
    return {"analysis": args.command, "computed_at": datetime.now(timezone.utc),
            "source": archive.evidence(), "result": result}


def main():
    parser = _args()
    args = parser.parse_args()
    try:
        with DemoArchive(args.archive) as archive:
            report = evaluate(archive, args)
        print(json.dumps(report, default=_to_json, indent=2, ensure_ascii=False, allow_nan=False))
    except (OSError, BadZipFile, csv.Error, KeyError, ValueError, DecimalException,
            OverflowError, ZoneInfoNotFoundError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
