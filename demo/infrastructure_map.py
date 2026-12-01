"""Aggregate demo infrastructure indicators over a caller-authorized office set."""

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from math import fsum

from backend.simulation.reliability import conditional_failure_probability
from demo.infrastructure_archive import InfrastructureArchive
from demo.overuse_map import overuse_layer
from demo.simulation_office import DAYS_PER_YEAR, FORECAST_DAYS, WEIBULL_BETA


WEIGHTS = {"high": 3, "medium": 2}
LOW_NOVELTY = 35


@dataclass(frozen=True)
class MapTotals:
    asset_count: int
    modeled_count: int
    weight: int
    modeled_weight: int
    novelty_sum: float
    expected_failures: float
    max_asset_probability: float | None
    critical_under_35: int
    risk_sum: float
    critical_max_probability: float | None
    incomplete_count: int

    def indicators(self):
        known = self.modeled_weight > 0
        return {
            "asset_count": self.asset_count, "modeled_count": self.modeled_count,
            "novelty_pct": self.novelty_sum / self.modeled_weight if known else None,
            "coverage": self.modeled_weight / self.weight if self.weight and not self.incomplete_count else None,
            "expected_failures": self.expected_failures if known and not self.incomplete_count else None,
            "weighted_risk": self.risk_sum / self.modeled_weight if known else None,
            "critical_max_probability": self.critical_max_probability,
            "incomplete_count": self.incomplete_count,
            "max_asset_probability": self.max_asset_probability,
            "critical_under_35": self.critical_under_35 if known else None,
        }


def _forecast(asset):
    age = asset["age_years"]
    lifetime = asset["life_years"]
    novelty = probability = None
    if age is not None and lifetime is not None:
        novelty = 100 * max(0, 1 - age / lifetime)
        probability = conditional_failure_probability(age, FORECAST_DAYS / DAYS_PER_YEAR, WEIBULL_BETA, lifetime)
    return {**asset, "novelty_pct": novelty, "failure_probability": probability}


def _totals(assets):
    weighted = [(asset, WEIGHTS.get(asset["criticality"], 1) * (asset["q_effective"] or 0)) for asset in assets]
    modeled = [(asset, weight) for asset, weight in weighted if asset["novelty_pct"] is not None and asset["q_effective"] is not None]
    known_risks = [asset for asset in assets if asset["failure_probability"] is not None]
    probabilities = [asset["failure_probability"] for asset in known_risks]
    return MapTotals(
        asset_count=len(assets), modeled_count=len(modeled), weight=sum(weight for _, weight in weighted),
        modeled_weight=sum(weight for _, weight in modeled),
        novelty_sum=fsum(asset["novelty_pct"] * weight for asset, weight in modeled),
        expected_failures=fsum(asset["failure_probability"] * asset["q_effective"] for asset, _ in modeled), max_asset_probability=max(probabilities, default=None),
        risk_sum=fsum(asset["failure_probability"] * weight for asset, weight in modeled),
        critical_max_probability=max((asset["failure_probability"] for asset in known_risks if asset["criticality"] == "high"), default=None),
        incomplete_count=len(assets) - len(modeled),
        critical_under_35=sum(asset["criticality"] == "high" and asset["novelty_pct"] < LOW_NOVELTY
                              for asset, _ in modeled),
    )


def _combine(totals):
    return MapTotals(
        asset_count=sum(total.asset_count for total in totals),
        modeled_count=sum(total.modeled_count for total in totals),
        weight=sum(total.weight for total in totals),
        modeled_weight=sum(total.modeled_weight for total in totals),
        novelty_sum=fsum(total.novelty_sum for total in totals),
        expected_failures=fsum(total.expected_failures for total in totals),
        max_asset_probability=max((total.max_asset_probability for total in totals
                                   if total.max_asset_probability is not None), default=None),
        critical_under_35=sum(total.critical_under_35 for total in totals),
        risk_sum=fsum(total.risk_sum for total in totals),
        critical_max_probability=max((total.critical_max_probability for total in totals if total.critical_max_probability is not None), default=None),
        incomplete_count=sum(total.incomplete_count for total in totals),
    )


class InfrastructureMap:
    def __init__(self, archive):
        self.archive = archive
        self.source = InfrastructureArchive(archive)
        self.dataset_id = archive.manifest["dataset_id"]
        self._cached_overuse = lru_cache(maxsize=8)(self._overuse_for_scope)

    def _assets(self, office_id, day):
        return [_forecast(asset) for asset in self.source.assets_at(office_id, day)]

    def overview(self, office_ids, as_of=None):
        day = self.source.validate_date(as_of)
        groups = defaultdict(list)
        offices = []
        office_totals = []
        for point in self.source.office_points(office_ids):
            totals = _totals(self._assets(point["id"], day))
            office_totals.append(totals)
            offices.append({**point, **totals.indicators()})
            groups[point["region_id"]].append((point, totals))

        regions = []
        for region_id, entries in sorted(groups.items()):
            points = [point for point, _ in entries if point["lat"] is not None and point["lon"] is not None]
            regions.append({
                "id": region_id, "name": self.source.region_names.get(region_id, region_id),
                "lat": fsum(point["lat"] for point in points) / len(points) if points else None,
                "lon": fsum(point["lon"] for point in points) / len(points) if points else None,
                "office_count": len(entries), **_combine([totals for _, totals in entries]).indicators(),
            })
        return {
            "dataset_id": self.dataset_id, "as_of": day.isoformat(),
            "date_min": self.source.date_min, "date_max": self.source.date_max,
            "horizon_days": FORECAST_DAYS, "offices": offices, "regions": regions,
            "summary": _combine(office_totals).indicators(),
        }

    def overuse(self, office_ids, resource, as_of=None):
        day = self.source.validate_date(as_of)
        return self._cached_overuse(tuple(sorted(office_ids)), resource, day)

    def _overuse_for_scope(self, office_ids, resource, day):
        return overuse_layer(self.archive, list(self.source.office_points(office_ids)), resource, day)

    def office(self, office_id, as_of=None):
        day = self.source.validate_date(as_of)
        points = self.source.office_points([office_id])
        if not points:
            raise LookupError("Отделение отсутствует в архиве карты.")
        assets = self._assets(office_id, day)
        return {"office": {**points[0], **_totals(assets).indicators()}, "assets": assets}
