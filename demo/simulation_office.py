"""Archive-backed office reliability scenarios for the local demonstration.

The Weibull parameters and queue inputs are illustrative assumptions, not
calibrated operating data. Legacy archive rows represent assemblies; explicit physical-unit groups use quantity.
"""

from datetime import date, timedelta
from functools import cached_property

from backend.simulation.analytical import analyze
from backend.simulation.runner import run
from demo.workflow_bridge import archive_rows
from demo.asset_risk import risk_unit_and_count


ADAPTER_VERSION = "office-archive-synthetic/2"
FORECAST_DAYS = 365
DAYS_PER_YEAR = 365.25
WEIBULL_BETA = 2


class ReplayUnavailable(ValueError):
    """A saved calculation cannot be reproduced by this demo."""


def _legacy_assembly_analysis(inputs):
    if any(asset.get("risk_unit", "assembly") != "assembly" for asset in inputs["assets"]):
        raise ValueError("Исходная версия поддерживает только сборки.")
    result = analyze(inputs)
    for risk in result["risks"]:
        risk.pop("q_effective", None)
    result["model_version"] = "sim-analytics/1.0.0"
    return result


def replay_office_run(saved):
    """Run the materialized snapshot with its original configuration and models."""
    analyzer = (_legacy_assembly_analysis if saved["versions"].get("analytical") == "sim-analytics/1.0.0"
                else analyze)
    try:
        result = run(saved["baseline"]["state"], saved["overrides"], analyzer,
                     expected_versions=saved["versions"], **saved["limits"])
    except ValueError as error:
        raise ReplayUnavailable(f"Повтор сохранённого расчёта недоступен: {error}.") from error
    for key in ("office_id", "asset_catalog", "forecast_only", "assumptions", "limitations"):
        result[key] = saved[key]
    original = {key: value for key, value in saved.items() if key != "elapsed_seconds"}
    replayed = {key: value for key, value in result.items() if key != "elapsed_seconds"}
    if replayed != original:
        raise ReplayUnavailable("Сохранённые и повторные результаты различаются. Новый запуск не записан.")
    return result


def _date(value, field):
    if not isinstance(value, str):
        raise ValueError(f"{field}: expected YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field}: expected YYYY-MM-DD") from None
    if parsed.isoformat() != value:
        raise ValueError(f"{field}: expected YYYY-MM-DD")
    return parsed


class OfficeSimulation:
    """Build a reproducible, office-scoped snapshot from an open DemoArchive."""

    def __init__(self, archive):
        self.archive = archive
        self.date_min = self.archive.start.isoformat()
        self._snapshot_date = _date(archive.manifest["snapshot_date"], "snapshot_date")
        self.date_max = self._snapshot_date.isoformat()

    @cached_property
    def _assets(self):
        assets = {}
        seen = set()
        for row in archive_rows(self.archive, "assets"):
            if row["id"] in seen:
                raise ValueError("assets.id: duplicate archive asset")
            seen.add(row["id"])
            assets.setdefault(row["office_id"], []).append(row)
        return assets

    def catalog(self, office_id, as_of):
        if not isinstance(office_id, str) or office_id not in self.archive.offices:
            raise ValueError("office_id: unknown archive office")
        day = _date(as_of, "as_of")
        if not self.archive.start <= day <= self._snapshot_date:
            raise ValueError("as_of: outside archive date bounds")
        assets = []
        for row in self._assets.get(office_id, []):
            installed = _date(row["installed_at"], "installed_at")
            retired = _date(row["retired_at"], "retired_at") if row["retired_at"] else None
            if installed <= day and (retired is None or day < retired):
                unit, effective = risk_unit_and_count(row)
                if effective is None:
                    raise ValueError(f"assets.{row['id']}: risk unit or quantity unavailable")
                assets.append({
                    "id": row["id"], "type": row["type"], "quantity": int(row["quantity"]),
                    "risk_unit": unit, "q_effective": effective,
                    "installed_at": row["installed_at"], "age_years": (day - installed).days / DAYS_PER_YEAR,
                    "life_years": float(row["lifetime_years"]),
                    "replacement_cost_rub": float(row["replacement_cost_rub"]),
                })
        return {"office_id": office_id, "as_of": as_of,
                "end_exclusive": (day + timedelta(days=FORECAST_DAYS)).isoformat(), "assets": assets}

    def compare(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("payload: expected an object")
        unknown = set(payload) - {"office_id", "as_of", "asset_id", "replacement_date"}
        if unknown:
            raise ValueError(f"payload.{sorted(unknown)[0]}: unsupported field")
        catalog = self.catalog(payload.get("office_id"), payload.get("as_of"))
        if not catalog["assets"]:
            raise ValueError("На дату среза в архиве нет активных позиций для этого ОПС.")
        start = _date(catalog["as_of"], "as_of")
        end = start + timedelta(days=FORECAST_DAYS)
        asset_id = payload.get("asset_id")
        replacement_date = payload.get("replacement_date")
        if asset_id is None:
            if replacement_date is not None:
                raise ValueError("replacement_date: requires asset_id")
            chosen = None
        else:
            if not isinstance(asset_id, str) or not asset_id:
                raise ValueError("asset_id: expected a nonempty string")
            chosen = next((item for item in catalog["assets"] if item["id"] == asset_id), None)
            if chosen is None:
                raise ValueError("asset_id: asset is not active in this office at as_of")
            day = _date(replacement_date, "replacement_date")
            if not start <= day < end:
                raise ValueError("replacement_date: outside the 365-day horizon")
        working_days = sum((start + timedelta(days=i)).weekday() < 5 for i in range(FORECAST_DAYS))
        office_id = catalog["office_id"]
        dataset_id = self.archive.manifest["dataset_id"]
        assets = [{"id": a["id"], "office_id": office_id, "age_years": a["age_years"],
                   "beta": WEIBULL_BETA, "eta_years": a["life_years"], "life_years": a["life_years"],
                   "risk_unit": a["risk_unit"], "quantity": a["quantity"]}
                  for a in catalog["assets"]]
        snapshot = {
            "id": f"{dataset_id}:{office_id}:{catalog['as_of']}", "version": ADAPTER_VERSION,
            "period": {"start": catalog["as_of"], "end": catalog["end_exclusive"],
                       "timezone": self.archive.offices[office_id].timezone},
            "calendar": {"working_days": working_days, "hours_per_workday": 8,
                         "basis": "assumed Monday-Friday; not office or crew schedule"},
            "units": {"time": "workday", "currency": "RUB", "asset_age": "year"},
            "sources": [{"id": dataset_id, "origin": "synthetic", "table": "assets.csv",
                         "sha256": self.archive.manifest["files"]["assets.csv"]["sha256"],
                         "snapshot_date": self.date_max, "as_of": catalog["as_of"],
                         "adapter_version": ADAPTER_VERSION, "assets": catalog["assets"]}],
            "inputs": {"planned": 0, "other": 0, "assets": assets,
                       "horizon_years": FORECAST_DAYS / DAYS_PER_YEAR, "working_days": working_days,
                       "mu": 4, "crews": 4, "candidates": [], "crew_cost": 0,
                       "waiting_loss": 0, "wait_limit_days": 1, "quantile": 0.95,
                       "budget": None, "max_wait_breach": None},
        }
        overrides = {} if chosen is None else {"data": {"replacements": [{
            "id": chosen["id"], "date": replacement_date, "capex": chosen["replacement_cost_rub"]}]}}
        result = run(snapshot, overrides, analyze)
        result["office_id"] = office_id
        result["asset_catalog"] = catalog["assets"]
        result["forecast_only"] = chosen is None
        result["assumptions"].extend([
            f"{ADAPTER_VERSION}: synthetic Weibull approximation beta=2, eta=archive lifetime; not calibrated failure rates.",
            "Legacy rows are assemblies; physical-unit groups use quantity; replacement covers the whole position. Archive prices are not repriced.",
            "Age and 365-day horizon use 365.25 days per year; working days assume Monday-Friday, not an office or crew schedule.",
            "Queue inputs are illustrative placeholders: planned=other=0, mu=4, crews=4, costs=0.",
        ])
        result["limitations"].append("Energy effect and payback are unavailable without an energy model and source data.")
        return result
