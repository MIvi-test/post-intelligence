"""Compare the staged v1 repository with the original fixture."""

import argparse
from datetime import date
from pathlib import Path
from backend.analytics.archive import DemoArchive
from backend.analytics.postgres_archive import PostgresArchiveSource
from backend.database import Database
from demo.home_rollup import charge_rollup
from demo.infrastructure_map import InfrastructureMap
from demo.savings_portfolio_data import portfolio_evidence

def check(database, dataset_id, fixture_path):
    source = PostgresArchiveSource(database, dataset_id)
    assert not source.has_table("ground_truth")
    assert not source.has_table("raw_readings")
    with DemoArchive(fixture_path) as fixture, DemoArchive(source=source) as stored:
        assert fixture.evidence() == stored.evidence()
        assert fixture.offices == stored.offices
        ids = set(fixture.offices)
        start, end = date(2026, 9, 1), date(2026, 10, 1)
        resources = ("electricity", "heat", "water", "gas")
        assert charge_rollup(fixture, ids, resources, start, end) == charge_rollup(stored, ids, resources, start, end)
        for resource in resources:
            subset = sorted(ids)[:20]
            left, right = ([arc.offices[oid] for oid in subset] for arc in (fixture, stored))
            assert list(fixture.daily(resource, left, start, end)) == list(stored.daily(resource, right, start, end)), resource
        assert InfrastructureMap(fixture).overview(sorted(ids), None) == InfrastructureMap(stored).overview(sorted(ids), None)
        assert portfolio_evidence(fixture, ids) == portfolio_evidence(stored, ids)
        print("Parity: evidence, offices, network charges and map, daily resources, portfolio evidence")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", required=True)
    parser.add_argument("--dataset-id", default="pei-demo-2026q3-v1")
    parser.add_argument("--fixture", type=Path, default=Path("dataset/pei-demo-2026q3-v1.zip"))
    args = parser.parse_args()
    check(Database(schema=args.schema), args.dataset_id, args.fixture)
