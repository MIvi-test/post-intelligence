from collections import Counter
from datetime import date
from unittest import TestCase
from zoneinfo import ZoneInfo

from dataset.generator.population import ARCHETYPES, COHORT_QUOTAS, REGIONS, build_population


class PopulationPlanTests(TestCase):
    def test_population_is_reproducible_and_matches_design(self):
        p = build_population()
        assert p == build_population()
        assert p != build_population(seed=7)
        assert (date.fromisoformat(p['metadata']['end_date_exclusive']) -
                date.fromisoformat(p['metadata']['start_date'])).days == 1096
        offices = p['offices']
        assert len(offices) == len({o['id'] for o in offices}) == 1200
        assert Counter(o['region_id'] for o in offices) == {r[0]: r[4] for r in REGIONS}
        assert Counter(o['type'] for o in offices) == {k: v[0] for k, v in ARCHETYPES.items()}
        truth = p['private_truth']['primary_cohort_by_office']
        assert set(truth) == {o['id'] for o in offices}
        assert Counter(truth.values()) == COHORT_QUOTAS
        controls = Counter((o['region_id'], o['type']) for o in offices if truth[o['id']] == 'control')
        assert all(controls[(r[0], kind)] >= 2 for r in REGIONS for kind in ARCHETYPES)


    def test_population_hierarchy_and_profile_bounds(self):
        p = build_population()
        regions = {r['id']: r for r in p['regions']}
        clusters = {c['id']: c for c in p['clusters']}
        points = {c['id']: c for c in p['climate_points']}
        settlements = {s['id']: s for s in p['settlements']}
        assert len(points) == 40 and len(clusters) == 60
        assert len({r['timezone'] for r in regions.values()}) >= 5
        assert len({r['office_quota'] for r in regions.values()}) > 1
        for region in regions.values():
            ZoneInfo(region['timezone'])
            assert 30 <= region['office_quota'] <= 120
        for o in p['offices']:
            _, area, workplaces, visitors, hours = ARCHETYPES[o['type']]
            for value, (low, high) in ((o['area_m2'], area), (o['workplaces'], workplaces),
                                       (o['visitors_open_day'], visitors), (o['hours_open_day'], hours)):
                assert low <= value <= high
            assert o['timezone'] == regions[o['region_id']]['timezone']
            assert clusters[o['cluster_id']]['region_id'] == o['region_id']
            assert clusters[o['cluster_id']]['climate_point_id'] == o['climate_point_id']
            assert points[o['climate_point_id']]['region_id'] == o['region_id']
            assert settlements[o['settlement_id']]['cluster_id'] == o['cluster_id']
        # Within each archetype, larger offices should have larger expected traffic.
        for kind in ARCHETYPES:
            group = sorted((o for o in p['offices'] if o['type'] == kind), key=lambda o: o['area_m2'])
            half = len(group) // 2
            assert sum(o['visitors_open_day'] for o in group[half:]) / len(group[half:]) > sum(o['visitors_open_day'] for o in group[:half]) / half
