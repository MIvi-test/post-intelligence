"""One-pass redistribution of customer demand after office closures."""

from collections import defaultdict
from math import fsum, isclose

from .runner import _name, _number, _record


MODEL_VERSION = "cascades/1"


def redistribute(offices, closures, *, check=lambda: None):
    """Return original/final demand, routed flows and loss in visits."""
    _record(offices, "offices")
    _record(closures, "closures")
    demand = {}
    available = {}
    for office_id, office in offices.items():
        _name(office_id, "offices.office_id")
        _record(office, f"offices.{office_id}")
        demand[office_id] = _number(office.get("visits"), f"offices.{office_id}.visits")
        available[office_id] = office.get("available", True)
        if type(available[office_id]) is not bool:
            raise ValueError(f"offices.{office_id}.available: expected bool")
    if closures.keys() - demand.keys():
        raise ValueError("closures: unknown source office")
    closed = set(closures) | {office for office, opened in available.items() if not opened}
    incoming = defaultdict(list)
    transfers = []
    lost = {}
    for source in sorted(closed):
        check()
        destinations = _record(closures.get(source, {}), f"closures.{source}")
        if destinations.keys() - demand.keys():
            raise ValueError(f"closures.{source}: unknown destination office")
        shares = {
            target: _number(share, f"closures.{source}.{target}", maximum=1)
            for target, share in sorted(destinations.items())
        }
        total = fsum(shares.values())
        if total > 1 and not isclose(total, 1, rel_tol=0, abs_tol=1e-12):
            raise ValueError(f"closures.{source}: shares exceed 1")
        sent = []
        for target, share in shares.items():
            if target in closed or not share:
                continue
            visits = demand[source] * (share / max(1, total))
            incoming[target].append(visits)
            sent.append(visits)
            transfers.append({"from": source, "to": target, "visits": visits})
        lost[source] = max(0, demand[source] - fsum(sent))
    final = {key: 0 if key in closed else fsum([value, *incoming[key]])
             for key, value in demand.items()}
    return {
        "model_version": MODEL_VERSION, "unit": "visits", "original": demand,
        "visits": final, "transfers": transfers, "lost_by_office": lost,
        "lost_or_deferred": fsum(lost.values()),
        "closed": sorted(closed),
    }
