"""Read-only infrastructure map adapter for an open synthetic demo archive."""

from datetime import date
from functools import cached_property
from math import isfinite

from demo.asset_risk import risk_unit_and_count
from demo.simulation_office import DAYS_PER_YEAR
from demo.workflow_bridge import archive_rows


def _date(value, field):
    if not isinstance(value, str):
        raise ValueError(f"{field}: expected YYYY-MM-DD")
    try:
        result = date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field}: expected YYYY-MM-DD") from None
    if result.isoformat() != value:
        raise ValueError(f"{field}: expected YYYY-MM-DD")
    return result


def _number(value, *, positive=False):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not isfinite(result) or (positive and result <= 0):
        return None
    return result


class InfrastructureArchive:
    """Expose scoped map inputs without aggregating or evaluating assets."""

    def __init__(self, archive):
        self.archive = archive
        self._date_min = archive.start.isoformat()
        self._snapshot_date = _date(archive.manifest["snapshot_date"], "snapshot_date")

    @property
    def date_min(self):
        return self._date_min

    @property
    def date_max(self):
        return self._snapshot_date.isoformat()

    def validate_date(self, as_of):
        day = self._snapshot_date if as_of is None else _date(as_of, "as_of")
        if not self.archive.start <= day <= self._snapshot_date:
            raise ValueError("as_of: outside archive date bounds")
        return day

    @cached_property
    def _offices(self):
        return {row["id"]: {"id": row["id"], "name": row["name"],
                             "region_id": row["region_id"], "lat": _number(row["lat"]),
                             "lon": _number(row["lon"])}
                for row in archive_rows(self.archive, "offices")}

    def office_points(self, office_ids):
        return [dict(self._offices[office_id]) for office_id in office_ids if office_id in self._offices]

    @cached_property
    def _region_names(self):
        return {row["id"]: row["name"] for row in archive_rows(self.archive, "regions")}

    @property
    def region_names(self):
        return dict(self._region_names)

    @cached_property
    def _assets(self):
        assets = {}
        for row in archive_rows(self.archive, "assets"):
            assets.setdefault(row["office_id"], []).append(row)
        return assets

    def assets_at(self, office_id, as_of):
        result = []
        for row in self._assets.get(office_id, []):
            installed = _date(row["installed_at"], "installed_at") if row["installed_at"] else None
            retired = _date(row["retired_at"], "retired_at") if row["retired_at"] else None
            if (installed is not None and installed > as_of) or (retired is not None and retired <= as_of):
                continue
            unit, effective = risk_unit_and_count(row)
            result.append({"id": row["id"], "type": row["type"], "quantity": _number(row.get("quantity")),
                           "risk_unit": unit, "q_effective": effective,
                           "criticality": row["criticality"], "status": row.get("status") or None,
                           "last_service_at": row.get("last_service_at") or None,
                           "next_service_at": row.get("next_service_at") or None,
                           "replacement_cost_rub": _number(row.get("replacement_cost_rub")),
                           "installed_at": installed.isoformat() if installed else None,
                           "age_years": (as_of - installed).days / DAYS_PER_YEAR if installed else None,
                           "life_years": _number(row["lifetime_years"], positive=True)})
        return result
