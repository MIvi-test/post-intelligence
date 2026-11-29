"""Reconstruct savings examples from the PEI dataset and preserve their provenance."""

import csv
import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from io import TextIOWrapper
from zipfile import ZipFile

from backend.savings.finance import PairedDay, paired_savings


def _money(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _decimal(value: str) -> Decimal | None:
    if not value:
        return None
    parsed = Decimal(value)
    if not parsed.is_finite():
        raise ValueError("archive decimal values must be finite")
    return parsed


def _one(rows, field: str, value: str) -> dict:
    matches = [row for row in rows if row[field] == value]
    if len(matches) != 1:
        raise ValueError(f"expected one row for {field}={value}")
    return matches[0]


class CaseStudies:
    def __init__(self, archive: ZipFile):
        self.archive = archive
        self.manifest = json.loads(archive.read("manifest.json"))
        if self.manifest.get("dataset_schema_version") != 1 or self.manifest.get("synthetic") is not True:
            raise ValueError("expected a synthetic PEI demo archive with dataset schema version 1")
        self.offices = {}
        for row in self.rows("offices"):
            key = row["id"]
            if key in self.offices:
                raise ValueError(f"duplicate archive office: {key}")
            self.offices[key] = row["region_id"]
        self.tariffs = {}
        for row in self.rows("tariffs"):
            key = row["id"]
            if key in self.tariffs:
                raise ValueError(f"duplicate archive tariff: {key}")
            self.tariffs[key] = row

    def rows(self, table: str):
        with self.archive.open(f"{table}.csv") as raw, TextIOWrapper(raw, encoding="utf-8") as source:
            yield from csv.DictReader(source, strict=True)

    def source(self, *tables: str) -> dict:
        files = {}
        for table in tables:
            filename = f"{table}.csv"
            expected = self.manifest["files"][filename]["sha256"]
            with self.archive.open(filename) as source:
                actual = hashlib.file_digest(source, "sha256").hexdigest()
            if actual != expected:
                raise ValueError(f"archive table does not match the manifest: {filename}")
            files[filename] = expected
        return {
            "dataset_id": self.manifest["dataset_id"],
            "data_origin": "synthetic",
            "dataset_schema_version": self.manifest["dataset_schema_version"],
            "verified_file_sha256": files,
        }

    def tariff(self, tariff_id: str, office_id: str, *, day: date | None):
        tariff = self.tariffs.get(tariff_id)
        if tariff is None:
            return None
        if (
            tariff["region_id"] != self.offices[office_id]
            or tariff["resource"] != "electricity"
            or tariff["unit"] != "kWh"
            or tariff["currency"] != "RUB"
            or tariff["component_type"] != "variable"
        ):
            raise ValueError(f"tariff {tariff_id} has incompatible office, resource, unit or component")
        if day is not None and not (
            date.fromisoformat(tariff["valid_from"]) <= day < date.fromisoformat(tariff["valid_to"])
        ):
            raise ValueError(f"tariff {tariff_id} is out of its effective period for {day}")
        return tariff

    def _lighting_proxy(self, office: str, start: date, end: date, before: dict, after: dict) -> dict:
        days = {}
        for row in self.rows("office_day"):
            if row["office_id"] != office or not start.isoformat() <= row["local_date"] < end.isoformat():
                continue
            day = date.fromisoformat(row["local_date"])
            if day in days:
                raise ValueError(f"duplicate office calendar day: {day}")
            days[day] = _decimal(row["open_hours"])
        known = [hours for hours in days.values() if hours is not None]
        if any(hours < 0 for hours in known):
            raise ValueError("office opening hours must be nonnegative")
        complete = len(known) == (end - start).days
        opened_days = sum(hours > 0 for hours in known) if complete else None

        ratings = []
        for asset in (before, after):
            power = _decimal(asset["power_w"])
            equivalent_hours = _decimal(asset["equivalent_hours_per_open_day"])
            count = int(asset["quantity"])
            if (
                asset["power_basis"] != "electrical_input" or power is None or equivalent_hours is None
                or count < 1 or power < 0 or equivalent_hours < 0
            ):
                ratings = []
                break
            ratings.append((Decimal(count) * power / Decimal(1000), equivalent_hours))
        proxy = None
        if opened_days is not None and ratings:
            (before_kw, before_hours), (after_kw, after_hours) = ratings
            proxy = opened_days * (before_kw * before_hours - after_kw * after_hours)
        return {
            "method": "rated electrical power times listed equivalent hours per open day",
            "opened_days": opened_days, "expected_days": (end - start).days, "known_calendar_days": len(known),
            "proxy_savings_kwh": proxy,
        }

    def led(self, measure_id: str) -> dict:
        measure = _one(self.rows("measures"), "id", measure_id)
        office = measure["office_id"]
        start = date.fromisoformat(measure["verification_start"])
        end = date.fromisoformat(measure["verification_end"])
        intervention = date.fromisoformat(measure["intervention_at"])
        if intervention > start:
            raise ValueError("the postperiod begins before the intervention")
        capex = _decimal(measure["capex_rub"])
        if capex is not None and (not capex.is_finite() or capex < 0):
            raise ValueError("measure CAPEX must be finite and nonnegative")

        asset_ids = {measure["asset_id"], measure["retired_asset_id"]}
        if len(asset_ids) != 2:
            raise ValueError("measure must identify two distinct assets")
        assets = [row for row in self.rows("assets") if row["id"] in asset_ids]
        before = _one(assets, "id", measure["retired_asset_id"])
        after = _one(assets, "id", measure["asset_id"])
        if any(row["office_id"] != office or row["resource"] != "electricity" for row in (before, after)):
            raise ValueError("measure assets do not belong to the expected office and resource")

        pairs = []
        pair_ids = []
        for row in self.rows("measure_days"):
            if row["measure_id"] != measure_id:
                continue
            day = date.fromisoformat(row["local_date"])
            if not start <= day < end:
                raise ValueError(f"paired observation {row['id']} is outside the documented postperiod")
            tariff = self.tariff(row["tariff_id"], office, day=day)
            pairs.append(PairedDay(
                day=day, resource="electricity", unit="kWh",
                baseline_quantity=_decimal(row["baseline_kwh"]),
                post_quantity=_decimal(row["actual_kwh"]),
                current_rate=_decimal(tariff["unit_rate"]) if tariff else None,
                current_tax_basis=tariff["vat_mode"] if tariff else None,
                current_tariff_id=tariff["id"] if tariff else None,
            ))
            pair_ids.append(row["id"])

        impact = paired_savings(pairs, start=start, end=end, resource="electricity", unit="kWh")
        gross_rounded = _money(impact["variable_savings_rub"])
        reference_quantity = _decimal(measure["modeled_savings_kwh"])
        reference_rubles = _decimal(measure["modeled_savings_rub"])
        proxy = self._lighting_proxy(office, start, end, before, after)
        modeled_quantity = impact["quantity_savings"]
        proxy_quantity = proxy["proxy_savings_kwh"]
        proxy["paired_minus_proxy_kwh"] = (
            modeled_quantity - proxy_quantity if modeled_quantity is not None and proxy_quantity is not None else None
        )
        return {
            "measure_id": measure_id,
            "office_id": office,
            "status": "modeled_postperiod",
            "intervention_date": intervention,
            "work_id": measure["work_id"],
            "asset_before": {"id": before["id"], "power_per_unit_w": _decimal(before["power_w"]),
                             "quantity": int(before["quantity"])},
            "asset_after": {"id": after["id"], "power_per_unit_w": _decimal(after["power_w"]),
                            "quantity": int(after["quantity"])},
            "baseline_method": measure["baseline_method"],
            "post_value_origin": "paired_synthetic_model",
            "pair_ids": pair_ids,
            "impact": impact,
            "engineering_cross_check": proxy,
            "variable_savings_display_rub": gross_rounded,
            "archive_reference": {
                "quantity_kwh": reference_quantity,
                "expected_scenario_kwh": _decimal(measure["expected_savings_kwh"]),
                "variable_savings_rub": reference_rubles,
                "quantity_matches": impact["quantity_savings"] == reference_quantity
                if impact["quantity_savings"] is not None and reference_quantity is not None else None,
                "rubles_match": gross_rounded == reference_rubles
                if gross_rounded is not None and reference_rubles is not None else None,
            },
            "economics": {
                "capex_rub": capex, "capex_origin": "synthetic_archive" if capex is not None else None,
                "annual_opex_delta_rub": None, "annual_net_savings_rub": None, "payback_months": None,
                "confirmed_savings_rub": None, "effect_interval": None,
            },
            "missing_for_further_calculation": {
                "annual_savings": ["year-round operating conditions and comparable consumption",
                                   "applicable rates for the annual horizon"],
                "payback": ["annual resource savings", "additional annual OPEX", "verified CAPEX"],
                "confirmed_savings": ["measured postperiod consumption", "frozen calibrated baseline",
                                      "records of other simultaneous interventions"],
                "effect_interval": ["validated uncertainty of the baseline and metering"],
            },
            "source": self.source("measures", "measure_days", "tariffs", "assets", "office_day", "offices"),
        }

    def tariff_change(self, office_id: str) -> dict:
        row = _one(self.rows("tariff_comparisons"), "office_id", office_id)
        day = date.fromisoformat(row["local_date"])
        current = self.tariff(row["current_tariff_id"], office_id, day=day)
        previous = self.tariff(row["previous_tariff_id"], office_id, day=None)
        if previous is not None and date.fromisoformat(previous["valid_to"]) != day:
            raise ValueError("prior tariff must end on the comparison day")
        quantity = _decimal(row["quantity_kwh"])
        current_rate = _decimal(current["unit_rate"]) if current else None
        prior_rate = _decimal(previous["unit_rate"]) if previous else None
        impact = paired_savings([
            PairedDay(
                day=day, resource="electricity", unit="kWh", baseline_quantity=quantity,
                post_quantity=quantity, current_rate=current_rate, prior_rate=prior_rate,
                current_tax_basis=current["vat_mode"] if current else None,
                prior_tax_basis=previous["vat_mode"] if previous else None,
                current_tariff_id=current["id"] if current else None,
                prior_tariff_id=previous["id"] if previous else None,
            )
        ], start=day, end=day + timedelta(days=1), resource="electricity", unit="kWh")

        prior_cost = _money(quantity * prior_rate) if quantity is not None and prior_rate is not None else None
        current_cost = _money(quantity * current_rate) if quantity is not None and current_rate is not None else None
        prior_reference = _decimal(row["counterfactual_cost_rub"])
        current_reference = _decimal(row["current_cost_rub"])
        return {
            "office_id": office_id,
            "status": "fixed_volume_price_scenario",
            "impact": impact,
            "variable_bill_change_display_rub": _money(impact["bill_change_rub"]),
            "recalculated_prior_variable_cost_rub": prior_cost,
            "recalculated_current_variable_cost_rub": current_cost,
            "archive_reference": {
                "prior_unit_rate_rub": prior_rate,
                "current_unit_rate_rub": current_rate,
                "prior_cost_rub": prior_reference,
                "current_cost_rub": current_reference,
                "prior_cost_matches": prior_cost == prior_reference
                if prior_cost is not None and prior_reference is not None else None,
                "current_cost_matches": current_cost == current_reference
                if current_cost is not None and current_reference is not None else None,
            },
            "source": self.source("tariff_comparisons", "tariffs", "offices"),
        }
