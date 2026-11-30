"""Network financial view of detector episodes and saved work assessments.

Amounts cover one resource and a half-open selected window. Model costs and
saved imported assessments are separate measures and must never be netted.
"""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from backend.analytics.anomalies import AnomalyPolicy, MODEL_VERSION, analyze_anomalies


def _amount(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def build_financial_screen(archive, points, resource, start, end, assessments):
    if resource not in archive.resources or not archive.start <= start < end <= archive.end or (end - start).days > 366:
        raise ValueError("Р’С‹Р±РµСЂРёС‚Рµ РґРѕСЃС‚СѓРїРЅС‹Р№ СЂРµСЃСѓСЂСЃ Рё РґР°С‚Сѓ Р°СЂС…РёРІР°.")
    # A repeated office must never duplicate its model or work amounts.
    points = list({point['id']: point for point in points if point['id'] in archive.offices}.values())
    policy = AnomalyPolicy()
    history = max(archive.start, start - timedelta(days=policy.max_history_days))
    offices = [archive.offices[p['id']] for p in points]
    applicable = archive.applicable(resource, offices)
    series = defaultdict(list)
    for row in archive.daily(resource, offices, history, end):
        series[row.office_id].append(row)
    by_office = defaultdict(list)
    seen = set()
    for assessment in assessments:
        office_id, work_id = assessment.get('office_id'), assessment.get('work_id')
        if office_id not in {p['id'] for p in points} or assessment.get('resource') != resource or not work_id or work_id in seen:
            continue
        seen.add(work_id)
        try:
            a, b = date.fromisoformat(str(assessment['start'])), date.fromisoformat(str(assessment['end']))
        except (KeyError, ValueError, TypeError):
            continue
        amount = _amount(assessment.get('variable_savings_rub'))
        if (assessment.get('status') != 'assessed' or assessment.get('source') != 'approved_import'
                or amount is None or not start <= a < b <= end):
            continue
        by_office[office_id].append((a, b, assessment, amount))
    rows = []
    for point in points:
        office_id = point['id']
        analysis = analyze_anomalies(series[office_id], start, end, policy=policy) if office_id in applicable else None
        episodes = []
        if analysis:
            for episode in analysis['episodes']:
                episodes.append({**episode, 'baseline': analysis['training'], 'validation': analysis['validation']})
        comparable = sum(d['observed'] is not None and d['confidence'] == 'validated_historical'
                         for d in analysis['days']) if analysis else 0
        complete = comparable == (end - start).days and all(e['estimated_cost_rub'] is not None for e in episodes)
        # Exclude every member of an overlapping group rather than arbitrarily crediting a work.
        candidates = sorted(by_office[office_id], key=lambda x: (x[0], x[1], x[2]['work_id']))
        accepted = [item for item in candidates if not any(item is not other and item[0] < other[1] and other[0] < item[1] for other in candidates)]
        rows.append({'id': office_id, 'name': point.get('name', office_id), 'applicable': office_id in applicable,
                     'comparable_days': comparable, 'eligible_days': (end-start).days if office_id in applicable else 0,
                     'episodes': episodes, 'model_cost_rub': sum((e['estimated_cost_rub'] for e in episodes), Decimal(0)) if complete else None,
                     'assessments': [a[2] for a in accepted], 'excluded_overlapping_assessments': len(candidates)-len(accepted),
                     'assessed_savings_rub': sum((a[3] for a in accepted), Decimal(0)) if accepted else None})
    model_rows = [r for r in rows if r['applicable']]
    model_complete = bool(model_rows) and all(r['model_cost_rub'] is not None for r in model_rows)
    saving_rows = [r for r in rows if r['assessed_savings_rub'] is not None]
    return {'resource': resource, 'unit': archive.resources[resource], 'period': {'start': start, 'end_exclusive': end},
            'source': archive.evidence(), 'model_version': MODEL_VERSION, 'offices': rows,
            'summary': {'model_cost_rub': sum((r['model_cost_rub'] for r in model_rows), Decimal(0)) if model_complete else None,
                        'model_cost_known_rub': sum((r['model_cost_rub'] for r in model_rows if r['model_cost_rub'] is not None), Decimal(0)),
                        'assessed_savings_rub': sum((r['assessed_savings_rub'] for r in saving_rows), Decimal(0)) if saving_rows else None,
                        'assessed_works': sum(len(r['assessments']) for r in rows),
                        'comparable_days': sum(r['comparable_days'] for r in rows), 'eligible_days': sum(r['eligible_days'] for r in rows),
                        'unpriced_or_unassessed_offices': sum(r['model_cost_rub'] is None for r in model_rows),
                        'excluded_overlapping_assessments': sum(r['excluded_overlapping_assessments'] for r in rows)}}
