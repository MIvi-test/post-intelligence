"""Translate the PEI demo archive to internal analytics observations."""

import csv
import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from io import TextIOWrapper
from itertools import islice
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pandas as pd

from backend.analytics.model import HourlyObservation, Observation, Office


def _decimal(value: str) -> Decimal | None:
    if value == "":
        return None
    parsed = Decimal(value)
    if not parsed.is_finite() or parsed < 0:
        raise ValueError("archive value must be finite and nonnegative")
    return parsed


class ZipRowSource:
    """Row source backed by the original demo ZIP, including byte-level checksums."""

    def __init__(self, archive: ZipFile):
        self.archive = archive
        self.manifest = json.loads(archive.read("manifest.json"))

    def has_table(self, table: str) -> bool:
        return f"{table}.csv" in self.archive.namelist()

    def rows(self, table: str, filters=None):
        with self.archive.open(f"{table}.csv") as raw, TextIOWrapper(raw, encoding="utf-8") as source:
            rows = csv.DictReader(source, strict=True)
            if filters is None:
                yield from rows
                return
            while batch := list(islice(rows, 4096)):
                frame = pd.DataFrame.from_records(batch)
                mask = pd.Series(True, index=frame.index)
                for column, allowed in filters.items():
                    mask &= frame[column].isin(allowed)
                yield from frame.loc[mask].to_dict("records")

    def verify_table(self, table: str) -> str:
        filename = f"{table}.csv"
        expected = self.manifest["files"][filename]["sha256"]
        with self.archive.open(filename) as source:
            actual = hashlib.file_digest(source, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"archive table does not match the manifest: {filename}")
        return actual


class DemoArchive:
    def __init__(self, path: Path | None = None, *, source=None):
        if (path is None) == (source is None):
            raise ValueError("provide exactly one archive path or row source")
        self.path = path
        self.source = source
        self._zip = None

    def __enter__(self):
        if self.source is None:
            self._zip = ZipFile(self.path)
            try:
                self.source = ZipRowSource(self._zip)
            except BaseException:
                self._zip.close()
                raise
        try:
            self.manifest = self.source.manifest
            if self.manifest.get("dataset_schema_version") not in (1, 2) or self.manifest.get("synthetic") is not True:
                raise ValueError("expected a synthetic PEI demo archive with dataset schema version 1 or 2")
            self.start = date.fromisoformat(self.manifest["start_date"])
            self.end = date.fromisoformat(self.manifest["end_date_exclusive"])
            self.offices = {}
            self.schedules = {}
            climate = {}
            climate_ids = set()
            for row in self._rows("climate_points"):
                climate_ids.add(row["id"])
                if self.manifest["dataset_schema_version"] == 1:
                    region = row["region_id"]
                    if region in climate:
                        raise ValueError(f"no unique climate point for region {region}")
                    climate[region] = row["id"]

            for row in self._rows("offices"):
                point = row.get("climate_point_id") if self.manifest["dataset_schema_version"] == 2 else climate.get(row["region_id"])
                if self.manifest["dataset_schema_version"] == 2 and point not in climate_ids:
                    raise ValueError(f"invalid climate point for office {row['id']}")
                office = Office(
                    row["id"], row["region_id"], row["group_id"], row["type"], row["heating_type"],
                    _decimal(row["area_m2"]), _decimal(row["heated_area_m2"]),
                    point, row["timezone"],
                )
                self._insert(self.offices, office.id, office)
                self.schedules[office.id] = row["schedule"]

            self.applicability = set()
            for row in self._rows("office_resources"):
                self.applicability.add((row["office_id"], row["resource"]))
            self.resources = {row["name"]: row["unit"] for row in self._rows("resource_types")}
            self.rates = {}
            for row in self._rows("tariffs"):
                if row["currency"] == "RUB" and row["component_type"] == "variable":
                    self._insert(self.rates, row["id"], row)
        except BaseException:
            if self._zip is not None:
                self._zip.close()
            raise
        return self

    def __exit__(self, *_):
        if self._zip is not None:
            self._zip.close()

    def rows(self, table: str, filters=None):
        return self.source.rows(table, filters=filters)

    def _rows(self, table: str, *, filters=None):
        return self.rows(table, filters=filters)

    def _local_rows(self, table, first, last, filters):
        reader = getattr(self.source, "local_rows", None)
        if reader is not None:
            yield from reader(table, first, last, filters)
        else:
            yield from (row for row in self._rows(table, filters=filters)
                        if first <= row["local_date"] < last)

    def has_table(self, table: str) -> bool:
        return self.source.has_table(table)

    def verify_table(self, table: str) -> str:
        return self.source.verify_table(table)

    def ground_truth(self):
        """Return scenario labels for evaluation after scoring."""
        if self.has_table("ground_truth"):
            yield from self._rows("ground_truth")

    @staticmethod
    def _insert(mapping, key, value):
        if key in mapping:
            raise ValueError(f"duplicate archive key: {key}")
        mapping[key] = value

    def select_offices(
        self, *, office_id: str | None = None, region_id: str | None = None,
        group_id: str | None = None,
    ) -> list[Office]:
        offices = [
            office for office in self.offices.values()
            if (office_id is None or office.id == office_id)
            and (region_id is None or office.region_id == region_id)
            and (group_id is None or office.group_id == group_id)
        ]
        if not offices:
            raise ValueError("no offices match the requested scope")
        return offices

    def applicable(self, resource: str, offices: list[Office]) -> set[str]:
        if resource not in self.resources:
            raise ValueError(f"unknown resource: {resource}")
        return {office.id for office in offices if (office.id, resource) in self.applicability}

    def _calendar(self, ids: set[str], first: str, last: str):
        result = {}
        for row in self._local_rows("office_day", first, last, {"office_id": ids}):
            office_id, local_day = row["office_id"], row["local_date"]
            if office_id in ids and first <= local_day < last:
                visitors = int(row["visitor_count"]) if row["visitor_count"] != "" else None
                if visitors is not None and visitors < 0:
                    raise ValueError("visitor count must be nonnegative")
                self._insert(result, (office_id, local_day), (_decimal(row["open_hours"]), visitors))
        return result

    def _weather(self, ids: set[str], first: str, last: str):
        climate = {self.offices[office_id].climate_point_id for office_id in ids}
        result = {}
        for row in self._local_rows("weather", first, last, {"climate_point_id": climate}):
            point, local_day = row["climate_point_id"], row["local_date"]
            if point in climate and first <= local_day < last:
                temperature = row.get("temperature_c")
                degrees = Decimal(temperature) if temperature else None
                self._insert(result, (point, local_day), (_decimal(row["hdd18"]), _decimal(row["cdd22"]), degrees))
        return result

    def _rate(self, row: dict) -> tuple[str | None, Decimal | None]:
        tariff = self.rates.get(row["tariff_id"])
        if tariff is None:
            return None, None
        if (
            tariff["region_id"] != self.offices[row["office_id"]].region_id
            or tariff["resource"] != row["resource"] or tariff["unit"] != row["unit"]
            or not tariff["valid_from"] <= row["local_date"] < tariff["valid_to"]
        ):
            raise ValueError(f"tariff does not match archive row {row['id']}")
        return tariff["id"], _decimal(tariff["unit_rate"])

    def known_incident_dates(self, office_ids, start, end):
        """Read operational incident periods without consulting evaluation labels."""
        dates = defaultdict(set)
        if not office_ids or not self.has_table("incidents"):
            return dates
        for row in self._rows("incidents", filters={"office_id": set(office_ids)}):
            office_id = row["office_id"]
            zone = ZoneInfo(self.offices[office_id].timezone)
            try:
                opened = datetime.fromisoformat(row["opened_at"])
                restored = datetime.fromisoformat(row["restored_at"]) if row["restored_at"] else None
            except (KeyError, ValueError):
                continue
            if opened.utcoffset() is None or (
                restored is not None and (restored.utcoffset() is None or restored <= opened)
            ):
                continue
            first = opened.astimezone(zone).date()
            last = (restored - timedelta(microseconds=1)).astimezone(zone).date() if restored else None
            left = max(start, first)
            right = min(end, last + timedelta(days=1)) if last is not None else end
            dates[office_id].update(left + timedelta(days=offset) for offset in range((right - left).days))
        return dates

    def daily(
        self, resource: str, offices: list[Office], start: date, end: date,
    ) -> Iterator[Observation]:
        if start >= end:
            raise ValueError("period must have positive duration")
        office_ids = self.applicable(resource, offices)
        if not office_ids:
            return
        first, last = start.isoformat(), end.isoformat()
        calendar = self._calendar(office_ids, first, last)
        weather = self._weather(office_ids, first, last)
        seen = set()
        for row in self._local_rows("consumption_intervals", first, last, {"office_id": office_ids, "resource": {resource}}):
            office, local_day = row["office_id"], row["local_date"]
            if row["resource"] != resource or office not in office_ids or not first <= local_day < last:
                continue
            key = office, local_day
            if key in seen:
                raise ValueError(f"multiple daily observations for {office} on {local_day}")
            seen.add(key)
            if row["unit"] != self.resources[resource]:
                raise ValueError(f"unexpected daily unit in observation {row['id']}")
            quantity = _decimal(row["quantity"])
            tariff_id, rate = self._rate(row)
            hours, visitors = calendar.get(key, (None, None))
            hdd, cdd, temperature = weather.get((self.offices[office].climate_point_id, local_day), (None, None, None))
            yield Observation(
                office, date.fromisoformat(local_day), resource, row["unit"], quantity,
                quantity * rate if quantity is not None and rate is not None else None,
                row["quality"], tariff_id, hours, visitors, hdd, cdd, rate, temperature,
            )

    def hourly(self, office: Office, start: date, end: date) -> Iterator[HourlyObservation]:
        yield from self.hourly_for_offices([office], start, end)

    def hourly_for_offices(self, offices: list[Office], start: date, end: date) -> Iterator[HourlyObservation]:
        if start >= end:
            raise ValueError("period must have positive duration")
        by_id = {office.id: office for office in offices}
        if not by_id:
            return
        first, last = start.isoformat(), end.isoformat()
        ids = set(by_id)
        calendar = self._calendar(ids, first, last)
        openings = {}
        for office_id, office in by_id.items():
            schedule = re.search(r"\b[0-2][0-9]:[0-5][0-9]\b", self.schedules[office_id])
            openings[office_id] = (time.fromisoformat(schedule.group()) if schedule else None, ZoneInfo(office.timezone))
        for row in self._local_rows("electricity_hourly", first, last, {"office_id": ids}):
            office_id, local_day = row["office_id"], row["local_date"]
            if office_id not in ids or not first <= local_day < last:
                continue
            opening, zone = openings[office_id]
            day = date.fromisoformat(local_day)
            left, right = datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"])
            opening_hours = calendar.get((office_id, local_day), (None, None))[0]
            is_open = None
            if opening_hours == 0:
                is_open = False
            elif opening_hours is not None and opening is not None:
                opened = datetime.combine(day, opening, zone).astimezone(timezone.utc)
                closed = opened + timedelta(microseconds=int(opening_hours * 3_600_000_000))
                if right <= opened or left >= closed:
                    is_open = False
                elif left >= opened and right <= closed:
                    is_open = True
            tariff_id, rate = self._rate(row)
            yield HourlyObservation(
                office_id, day, left, right, _decimal(row["quantity"]), row["unit"],
                is_open, row["quality"], rate, tariff_id,
            )

    def evidence(self) -> dict:
        return {
            **{key: self.manifest[key] for key in ("snapshot_date", "as_of", "seed") if key in self.manifest},
            "dataset_id": self.manifest["dataset_id"],
            "dataset_schema_version": self.manifest["dataset_schema_version"],
            "data_origin": "synthetic",
            "archive_start": self.start,
            "archive_end_exclusive": self.end,
        }
