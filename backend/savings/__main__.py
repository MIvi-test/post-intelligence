"""Explain savings opportunities and reproduce calculations on PEI demo data."""

import argparse
import csv
import json
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfoNotFoundError

from backend.analytics.anomalies import AnomalyPolicy, analyze_anomalies
from backend.analytics.archive import DemoArchive
from backend.analytics.night import detect_night_overuse
from backend.savings.case_studies import CaseStudies
from backend.savings.finance import annual_scenario
from backend.savings.recommendations import recommend_daily, recommend_night


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("dataset/pei-demo-2026q3-v1.zip"))
    commands = parser.add_subparsers(dest="command", required=True)

    recommend = commands.add_parser("recommend")
    recommend.add_argument("office_id")
    recommend.add_argument("start", type=date.fromisoformat, help="inclusive local date")
    recommend.add_argument("end", type=date.fromisoformat, help="exclusive local date")
    recommend.add_argument("--resource", default="electricity")
    recommend.add_argument("--method", choices=("daily", "night"), default="daily")

    led = commands.add_parser("led")
    led.add_argument("--measure-id", default="DEMO-OPS-0021/led")
    tariff = commands.add_parser("tariff-change")
    tariff.add_argument("--office-id", default="DEMO-OPS-0025")

    annual = commands.add_parser("annual")
    annual.add_argument("--unit", default="kWh", help="unit for annual consumption and rate")
    annual.add_argument("--area", type=Decimal, required=True)
    annual.add_argument("--annual-intensity", type=Decimal, required=True)
    annual.add_argument("--rate", type=Decimal, required=True)
    annual.add_argument("--reduction", type=Decimal, required=True, help="fraction from 0 to 1")
    annual.add_argument("--capex", type=Decimal)
    annual.add_argument("--annual-opex-delta", type=Decimal)
    return parser


def _recommend(args):
    if args.start >= args.end:
        raise ValueError("analysis period must have positive duration")
    with DemoArchive(args.archive) as archive:
        office, = archive.select_offices(office_id=args.office_id)
        if args.resource not in archive.resources:
            raise ValueError(f"unknown resource: {args.resource}")
        if args.method == "night" and args.resource != "electricity":
            raise ValueError("nighttime analysis requires electricity")
        evidence = archive.evidence()
        source_tables = ["offices", "office_resources", "resource_types", "tariffs", "office_day"]
        source_tables.extend(["electricity_hourly"] if args.method == "night"
                             else ["consumption_intervals", "climate_points", "weather"])
        evidence["declared_file_sha256"] = {
            filename: archive.manifest["files"][filename]["sha256"]
            for table in source_tables if (filename := f"{table}.csv") in archive.manifest["files"]
        }
        if not archive.applicable(args.resource, [office]):
            return {
                "office_id": office.id, "resource": args.resource,
                "status": "unavailable", "reason": "resource is not applicable to the office",
                "recommendations": [], "source": evidence,
            }
        dataset_id = evidence["dataset_id"]
        if args.method == "night":
            lookback = 42
            left = max(archive.start, args.start - timedelta(days=lookback))
            rows = archive.hourly(office, left, args.end) if left < args.end else ()
            analysis = detect_night_overuse(
                rows, office_id=office.id, timezone_name=office.timezone,
                start=args.start, end=args.end, lookback_days=lookback,
            )
            cards = recommend_night(analysis, dataset_id=dataset_id)
        else:
            policy = AnomalyPolicy()
            left = max(archive.start, args.start - timedelta(days=policy.max_history_days))
            rows = archive.daily(args.resource, [office], left, args.end) if left < args.end else ()
            analysis = analyze_anomalies(rows, args.start, args.end, policy=policy)
            if analysis["office_id"] is None:
                analysis = {**analysis, "office_id": office.id, "resource": args.resource,
                            "unit": archive.resources[args.resource]}
            cards = recommend_daily(analysis, dataset_id=dataset_id)

    return {"office_id": office.id, "resource": args.resource, "method": args.method,
            "period": {"start": args.start, "end_exclusive": args.end},
            "status": analysis["status"], "source": evidence, "analytics": analysis,
            "recommendations": cards}


def evaluate(args):
    if args.command == "annual":
        if not args.unit.strip():
            raise ValueError("unit must be nonempty")
        result = annual_scenario(
            area=args.area, annual_intensity=args.annual_intensity,
            rate=args.rate, reduction=args.reduction, capex=args.capex,
            annual_opex_delta=args.annual_opex_delta,
        )
        return {**result, "unit": args.unit}
    if args.command == "recommend":
        return _recommend(args)
    with ZipFile(args.archive) as archive:
        case = CaseStudies(archive)
        if args.command == "led":
            return case.led(args.measure_id)
        return case.tariff_change(args.office_id)


def _encode(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"unsupported result type: {type(value).__name__}")


def main():
    parser = _parser()
    args = parser.parse_args()
    try:
        result = evaluate(args)
        print(json.dumps(
            {"calculation": args.command, "computed_at": datetime.now(timezone.utc), "result": result},
            default=_encode, ensure_ascii=False, indent=2, allow_nan=False,
        ))
    except (OSError, BadZipFile, csv.Error, KeyError, ValueError, DecimalException,
            OverflowError, ZoneInfoNotFoundError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
