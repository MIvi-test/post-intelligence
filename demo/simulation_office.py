"""Archive-backed office reliability scenarios for the local demonstration.

The Weibull parameters and queue inputs are illustrative assumptions, not
calibrated operating data. One archive row is one modelled logical position,
even when its quantity represents a group of physical items.
"""

from datetime import date, timedelta

from backend.simulation.analytical import analyze
from backend.simulation.runner import run


ADAPTER_VERSION = "office-archive-synthetic/1"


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
        self.date_min = archive.start.isoformat()
        self.date_max = _date(archive.manifest["snapshot_date"], "snapshot_date").isoformat()
        self._assets = {}
        seen = set()
        for row in archive._rows("assets"):
            if row["id"] in seen:
                raise ValueError("assets.id: duplicate archive asset")
            seen.add(row["id"])
            self._assets.setdefault(row["office_id"], []).append(dict(row))

    def catalog(self, office_id, as_of):
        if not isinstance(office_id, str) or office_id not in self.archive.offices:
            raise ValueError("office_id: unknown archive office")
        day = _date(as_of, "as_of")
        if not self.archive.start <= day <= _date(self.date_max, "snapshot_date"):
            raise ValueError("as_of: outside archive date bounds")
        assets = []
        for row in self._assets.get(office_id, []):
            installed = _date(row["installed_at"], "installed_at")
            retired = _date(row["retired_at"], "retired_at") if row["retired_at"] else None
            if installed <= day and (retired is None or day < retired):
                assets.append({
                    "id": row["id"], "type": row["type"], "quantity": int(row["quantity"]),
                    "installed_at": row["installed_at"], "age_years": (day - installed).days / 365.25,
                    "life_years": float(row["lifetime_years"]),
                    "replacement_cost_rub": float(row["replacement_cost_rub"]),
                })
        return {"office_id": office_id, "as_of": as_of,
                "end_exclusive": (day + timedelta(days=365)).isoformat(), "assets": assets}

    def compare(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("payload: expected an object")
        unknown = set(payload) - {"office_id", "as_of", "asset_id", "replacement_date"}
        if unknown:
            raise ValueError(f"payload.{sorted(unknown)[0]}: unsupported field")
        catalog = self.catalog(payload.get("office_id"), payload.get("as_of"))
        asset_id = payload.get("asset_id")
        replacement_date = payload.get("replacement_date")
        if asset_id is None:
            if replacement_date is not None:
                raise ValueError("replacement_date: requires asset_id")
            chosen = None
        else:
            if not isinstance(asset_id, str) or not asset_id:
                raise ValueError("asset_id: expected a nonempty string")
            chosen = next ( (item for item in catalog["assets"] if item["id"] == asset_id), None)
            if chosen is None:
                raise ValueError("asset_id: asset is not active in this office at as_of")
            day = _date(replacement_date, "replacement_date")
            if not _date(catalog["as_of"], "as_of") <= day < _date(catalog["end_exclusive"], "end_exclusive"):
                raise ValueError("replacement_date: outside the 365-day horizon")
        start = _date(catalog["as_of"], "as_of")
        working_days = sum((start + timedelta(days=i)).weekday() < 5 for i in range(365))
        office_id = catalog["office_id"]
        dataset_id = self.archive.manifest["dataset_id"]
        assets = [{"id": a["id"], "office_id": office_id, "age_years": a["age_years"],
                   "beta": 2, "eta_years": a["life_years"], "life_years": a["life_years"]}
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
                       "horizon_years": 365 / 365.25, "working_days": working_days,
                       "mu": 4, "crews": 4, "candidates": [], "crew_cost": 0,
                       "waiting_loss": 0, "wait_limit_days": 1, "quantile": 0.95,
                       "budget": None, "max_wait_breach": None},
        }
        overrides = {} if chosen is None else {"data": {"replacements": [{
            "id": chosen["id"], "date": replacement_date, "capex": chosen["replacement_cost_rub"]}]}}
        result = run(snapshot, overrides, analyze)
        result["asset_catalog"] = catalog["assets"]
        result["forecast_only"] = chosen is None
        result["assumptions"].extend([
            f"{ADAPTER_VERSION}: synthetic Weibull approximation beta=2, eta=archive lifetime; not calibrated failure rates.",
            "A row is one logical position regardless of quantity; replacement cost is the archive row cost.",
            "Age and 365-day horizon use 365.25 days per year; working days assume Monday-Friday, not an office or crew schedule.",
            "Queue inputs are illustrative placeholders: planned=other=0, mu=4, crews=4, costs=0.",
        ])
        result["limitations"].append("Energy effect and payback are unavailable without an energy model and source data.")
        return result
