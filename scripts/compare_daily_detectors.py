"""Compare daily detector versions on deterministic archive samples; labels are evaluation only."""
import importlib.util
import json
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from backend.analytics.archive import DemoArchive
from backend.analytics.anomalies import analyze_anomalies
from backend.analytics.validation import comparable_daily_day

ARCHIVE = Path('dataset/pei-demo-2026q3-v1.zip')
PERIODS = [(date(2025, 7, 1), date(2025, 10, 1)),
           (date(2026, 1, 1), date(2026, 4, 1)),
           (date(2026, 7, 1), date(2026, 10, 1))]


def summarize_coverage(reports, start, end):
    """Separate absence of an alert from absence of comparable observations."""
    expected_days = (end - start).days
    counts = [sum(comparable_daily_day(day) for day in report['days']) for report in reports]
    return {
        'comparable_days': sum(counts),
        'expected_days': expected_days * len(reports),
        'full_coverage_offices': sum(count == expected_days for count in counts),
        'incomplete_coverage_offices': sum(count < expected_days for count in counts),
        'no_episode_full_coverage': sum(not report['episodes'] and count == expected_days
                                        for report, count in zip(reports, counts)),
        'no_episode_incomplete_coverage': sum(not report['episodes'] and count < expected_days
                                              for report, count in zip(reports, counts)),
    }


def main():
    # Pin the historical implementation, so reruns do not depend on the current branch.
    source = subprocess.check_output(['git', 'show', 'cfbced8:backend/analytics/anomalies.py'])
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'old_detector.py'
        path.write_bytes(source)
        spec = importlib.util.spec_from_file_location('old_detector', path)
        old = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = old
        spec.loader.exec_module(old)
        with DemoArchive(ARCHIVE) as archive:
            labels = list(archive.ground_truth())
            clean = {r['office_id'] for r in labels if r['scenario_id'] == 'clean_control'}
            labeled = {r['office_id'] for r in labels}
            # Evenly spaced IDs from offices without any scenario label; no claim they are clean.
            unlabeled = sorted(set(archive.offices) - labeled)[::7][:40]
            ids = sorted(clean | set(unlabeled) | {'DEMO-OPS-0012', 'DEMO-OPS-0015', 'DEMO-OPS-0017'})
            series = defaultdict(list)
            for resource in ('electricity', 'water'):
                for row in archive.daily(resource, [archive.offices[x] for x in ids],
                                         PERIODS[0][0] - timedelta(days=730), PERIODS[-1][1]):
                    series[row.office_id, resource].append(row)
            results = []
            for start, end in PERIODS:
                for version, detector in [('daily-ridge-1', old.analyze_anomalies), ('daily-ridge-2', analyze_anomalies)]:
                    for group, members in [('labeled_clean', sorted(clean)), ('unlabeled', unlabeled)]:
                        reports = [detector(series[x, 'electricity'], start, end) for x in members]
                        results.append({'period': [str(start), str(end)], 'version': version, 'group': group,
                                        'offices': len(members), 'available': sum(r['status'] == 'available' for r in reports),
                                        'offices_with_episode': sum(bool(r['episodes']) for r in reports),
                                        'episodes': sum(len(r['episodes']) for r in reports),
                                        **summarize_coverage(reports, start, end)})
                    for office, resource in [('DEMO-OPS-0012', 'electricity'), ('DEMO-OPS-0015', 'water'), ('DEMO-OPS-0017', 'electricity')]:
                        r = detector(series[office, resource], start, end)
                        results.append({'period': [str(start), str(end)], 'version': version, 'office': office,
                                        'resource': resource, 'episodes': [[str(e['start']), str(e['end'])] for e in r['episodes']],
                                        'warm_diagnostic': r.get('warm_open_day_diagnostic')})
            # Post-hoc labeled-window inspection only; never used by the detector.
            office = archive.offices['DEMO-OPS-0017']
            rows = series[office.id, 'electricity']
            daily = {row.day: row for row in rows}
            report = analyze_anomalies(rows, *PERIODS[-1])
            bounds = [(date(2026, 7, 1), date(2026, 7, 13)),
                      (date(2026, 7, 13), date(2026, 7, 27)),
                      (date(2026, 7, 27), date(2026, 10, 1))]
            hourly = list(archive.hourly(office, *PERIODS[-1]))
            detail = []
            for start, end in bounds:
                selected = [d for d in report['days'] if start <= d['day'] < end
                            and d['observed'] is not None and d['expected'] is not None
                            and d['baseline_method'] == 'weather_adjusted'
                            and daily[d['day']].temperature_c is not None
                            and daily[d['day']].temperature_c >= 21 and daily[d['day']].open_hours > 0]
                selected_dates = {d['day'] for d in selected}
                profile = {}
                for opened in (True, False):
                    measurements = [h.quantity for h in hourly if h.day in selected_dates
                                    and h.is_open is opened and h.quantity is not None]
                    profile[str(opened)] = {'hours': len(measurements),
                                            'mean_quantity': sum(measurements) / len(measurements) if measurements else None}
                detail.append({'start': start, 'end_exclusive': end, 'warm_days': len(selected),
                               'observed': sum(d['observed'] for d in selected),
                               'expected': sum(d['expected'] for d in selected), 'hourly': profile})
            print(json.dumps({'archive': archive.evidence(), 'unlabeled_offices': unlabeled,
                              'hvac_window_inspection': detail, 'results': results},
                             default=str, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
