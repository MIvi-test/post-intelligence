"""Score strong episodes and matched independent controls using offline labels."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from random import Random

from backend.analytics.anomalies import analyze_anomalies, resource_anomaly_policy
from backend.analytics.archive import DemoArchive


def evaluate(archive, truth):
    if truth["dataset_id"] != archive.manifest["dataset_id"]:
        raise ValueError("Offline labels belong to a different dataset.")
    rng = Random(231)
    drift_rng = Random(232)
    windows = defaultdict(list)
    for episode in truth["episodes"]:
        if episode["kind"] not in {"strong", "drift"}:
            continue
        resource = episode["resource"]
        windows[resource].append((episode["office_id"], date.fromisoformat(episode["start"]),
                                  date.fromisoformat(episode["end_exclusive"]), episode["kind"]))
    metrics = {}
    for resource, cases in sorted(windows.items()):
        policy = resource_anomaly_policy(resource)
        controls = sorted(archive.applicable(resource, [archive.offices[key] for key in truth["controls"]]))
        cases += [(rng.choice(controls), start, end, "control")
                  for _, start, end, kind in cases if kind == "strong"]
        cases += [(drift_rng.choice(controls), start, end, "drift_control")
                  for _, start, end, kind in cases if kind == "drift"]
        offices = [archive.offices[key] for key in sorted({office for office, *_ in cases})]
        series = defaultdict(list)
        for row in archive.daily(resource, offices, archive.start, max(end for _, _, end, _ in cases)):
            series[row.office_id].append(row)
        counts = defaultdict(Counter)
        predictions = {}
        for office, start, end, kind in cases:
            key = office, start, end
            if key not in predictions:
                predictions[key] = analyze_anomalies(series[office], start, end, policy=policy)
            result = predictions[key]
            if kind in {"drift", "drift_control"}:
                hit = bool(result["loss_categories"]["potential"] or result["episodes"])
            else:
                hit = bool(result["episodes"])
            counts[kind]["windows"] += 1
            counts[kind]["alerts"] += hit
            counts[kind]["without_comparable_baseline"] += result["status"] != "available"
        metrics[resource] = {
            kind: {**tally, "alert_rate": tally["alerts"] / tally["windows"]}
            for kind, tally in counts.items()
        }
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("truth", type=Path)
    args = parser.parse_args()
    truth = json.loads(args.truth.read_text(encoding="utf-8"))
    with DemoArchive(args.archive) as archive, args.archive.open("rb") as stream:
        metrics = evaluate(archive, truth)
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    accepted = bool(metrics) and all(
        item["strong"]["alert_rate"] >= .90 and item["control"]["alert_rate"] <= .05
        and item["drift_control"]["alert_rate"] <= .05
        for item in metrics.values()
    )
    print(json.dumps({"dataset_id": truth["dataset_id"], "archive_sha256": checksum,
                      "accepted": accepted, "resources": metrics}, indent=2))
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
