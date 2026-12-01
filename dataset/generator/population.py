"""Deterministic, internal population plan for the v2 synthetic generator.

This is not a runtime export. In particular, cohort assignments are truth and
must never be copied into an application archive or database.
"""
from collections import Counter
from random import Random

DATASET_ID = 'pei-demo-2026q3-v2'
GENERATOR_VERSION = 'population-1'
SEED = 20260930
START_DATE = '2023-10-01'
END_DATE_EXCLUSIVE = '2026-10-01'
AS_OF = '2026-09-30'

# Synthetic planning weights, not a description of the actual postal network.
# id, name, timezone, climate, office quota
REGIONS = (
    ('moscow', 'Москва', 'Europe/Moscow', 'temperate', 110),
    ('moscow_oblast', 'Московская область', 'Europe/Moscow', 'temperate', 90),
    ('leningrad', 'Ленинградская область', 'Europe/Moscow', 'temperate', 80),
    ('novgorod', 'Новгородская область', 'Europe/Moscow', 'temperate', 75),
    ('pskov', 'Псковская область', 'Europe/Moscow', 'temperate', 75),
    ('yaroslavl', 'Ярославская область', 'Europe/Moscow', 'temperate', 70),
    ('arkhangelsk', 'Архангельская область', 'Europe/Moscow', 'northern', 65),
    ('murmansk', 'Мурманская область', 'Europe/Moscow', 'northern', 65),
    ('vologda', 'Вологодская область', 'Europe/Moscow', 'northern', 60),
    ('nizhny_novgorod', 'Нижегородская область', 'Europe/Moscow', 'continental', 55),
    ('tatarstan', 'Татарстан', 'Europe/Moscow', 'continental', 55),
    ('udmurtia', 'Удмуртия', 'Europe/Samara', 'continental', 50),
    ('sverdlovsk', 'Свердловская область', 'Asia/Yekaterinburg', 'continental', 50),
    ('chelyabinsk', 'Челябинская область', 'Asia/Yekaterinburg', 'continental', 50),
    ('tyumen', 'Тюменская область', 'Asia/Yekaterinburg', 'continental', 45),
    ('omsk', 'Омская область', 'Asia/Omsk', 'continental', 45),
    ('novosibirsk', 'Новосибирская область', 'Asia/Novosibirsk', 'continental', 40),
    ('krasnoyarsk', 'Красноярский край', 'Asia/Krasnoyarsk', 'continental', 30),
    ('rostov', 'Ростовская область', 'Europe/Moscow', 'southern', 45),
    ('krasnodar', 'Краснодарский край', 'Europe/Moscow', 'southern', 45),
)
# quota, area m², workplaces, visitors/open day, hours/open day
ARCHETYPES = {
    'rural_small': (360, (25, 70), (1, 2), (10, 60), (4, 8)),
    'settlement': (240, (50, 120), (2, 4), (35, 150), (6, 9)),
    'urban_medium': (480, (90, 220), (3, 7), (80, 350), (8, 12)),
    'urban_large': (120, (200, 450), (6, 12), (200, 700), (9, 12)),
}
COHORT_QUOTAS = {'control': 720, 'physical': 240, 'explainable': 120, 'data_quality': 120}


def _scaled(bounds, x):
    return bounds[0] + (bounds[1] - bounds[0]) * x


def build_population(seed=SEED):
    """Return reproducible hierarchy, office profiles and separate private truth.

    Callers must reserve control offices' clean windows while injecting events.
    No scenario, readings, archive or import is produced here.
    """
    rng = Random(seed)
    regions, clusters, points, settlements, offices = [], [], [], [], []
    remaining = {name: spec[0] - 2 * len(REGIONS) for name, spec in ARCHETYPES.items()}
    controls = []
    for region_id, name, tz, climate, quota in REGIONS:
        regions.append({'id': region_id, 'name': name, 'timezone': tz,
                        'climate': climate, 'office_quota': quota})
        for p in range(2):
            points.append({'id': f'{region_id}-climate-{p+1}', 'region_id': region_id,
                           'climate': climate})
        for c in range(3):
            cluster_id = f'{region_id}-cluster-{c+1}'
            clusters.append({'id': cluster_id, 'region_id': region_id,
                             'climate_point_id': f'{region_id}-climate-{c % 2 + 1}'})
            settlements.append({'id': f'{cluster_id}-settlement', 'cluster_id': cluster_id,
                                'region_id': region_id})
        types = [kind for kind in ARCHETYPES for _ in range(2)]
        for _ in range(quota - len(types)):
            kind = rng.choices(list(remaining), weights=list(remaining.values()), k=1)[0]
            remaining[kind] -= 1
            types.append(kind)
        rng.shuffle(types)
        seen = Counter()
        for i, kind in enumerate(types):
            _, area_range, desk_range, visitor_range, hour_range = ARCHETYPES[kind]
            # Shared latent size couples the three characteristics; bounded noise
            # avoids making them exact functions of one another.
            size = rng.triangular(0, 1, .45)
            desk_factor = min(1, max(0, .75 * size + .25 * rng.random()))
            visitor_factor = min(1, max(0, .70 * size + .30 * rng.random()))
            cluster_id = f'{region_id}-cluster-{i % 3 + 1}'
            office_id = f'DEMO-OPS-{len(offices)+1:04d}'
            offices.append({'id': office_id, 'region_id': region_id, 'type': kind,
                            'timezone': tz, 'cluster_id': cluster_id,
                            'settlement_id': f'{cluster_id}-settlement',
                            'climate_point_id': f'{region_id}-climate-{(i % 3) % 2 + 1}',
                            'area_m2': round(_scaled(area_range, size), 2),
                            'workplaces': round(_scaled(desk_range, desk_factor)),
                            'visitors_open_day': round(_scaled(visitor_range, visitor_factor)),
                            'hours_open_day': round(rng.uniform(*hour_range), 1)})
            seen[kind] += 1
            if seen[kind] <= 2:
                controls.append(office_id)
    assert not any(remaining.values())
    reserved_controls = set(controls)
    available = [office['id'] for office in offices if office['id'] not in reserved_controls]
    rng.shuffle(available)
    extra_controls = COHORT_QUOTAS['control'] - len(controls)
    controls.extend(available[:extra_controls])
    rest = available[extra_controls:]
    cohort_by_office = {office_id: 'control' for office_id in controls}
    pos = 0
    for cohort in ('physical', 'explainable', 'data_quality'):
        for office_id in rest[pos:pos + COHORT_QUOTAS[cohort]]:
            cohort_by_office[office_id] = cohort
        pos += COHORT_QUOTAS[cohort]
    return {
        'metadata': {'dataset_id': DATASET_ID, 'generator_version': GENERATOR_VERSION,
                     'seed': seed, 'start_date': START_DATE,
                     'end_date_exclusive': END_DATE_EXCLUSIVE, 'as_of': AS_OF,
                     'region_quotas': {region[0]: region[4] for region in REGIONS},
                     'archetype_quotas': {key: value[0] for key, value in ARCHETYPES.items()},
                     'cohort_quotas': COHORT_QUOTAS.copy()},
        'regions': regions, 'climate_points': points, 'clusters': clusters,
        'settlements': settlements, 'offices': offices,
        'private_truth': {'primary_cohort_by_office': cohort_by_office},
    }
