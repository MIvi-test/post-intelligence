"""Measure the unchanged daily detector against the private v2 cohort plan."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter

from backend.analytics.anomalies import AnomalyPolicy, analyze_anomalies
from backend.analytics.archive import DemoArchive
from dataset.generator.population import DATASET_ID, build_population

START, END = date(2026, 7, 1), date(2026, 10, 1)


def predictions(archive, resource):
    policy = AnomalyPolicy()
    groups = defaultdict(list)
    history = max(archive.start, START - timedelta(days=policy.max_history_days))
    for observation in archive.daily(resource, list(archive.offices.values()), history, END):
        groups[observation.office_id].append(observation)
    episodes = {}
    for office_id in archive.offices:
        report = analyze_anomalies(groups.pop(office_id, []), START, END, policy=policy)
        episodes[office_id] = report["episodes"]
    return episodes


def score(by_resource):
    plan = build_population()
    cohorts = plan["private_truth"]["primary_cohort_by_office"]
    counts = defaultdict(Counter)
    examples = {}
    for number, office in enumerate(plan["offices"], 1):
        key = f"V2-OPS-{number:04d}"
        cohort = cohorts[office["id"]]
        for resource, estimates in by_resource.items():
            episodes = estimates[key]
            if cohort == "physical":
                expected_resource = "electricity" if number % 2 else "water"
                if resource != expected_resource:
                    continue
                left = date(2026, 7, 15) + timedelta(days=number % 53)
                right = left + timedelta(days=8 + number % 5)
                matches = [episode for episode in episodes if
                           2 * (min(right, episode["end"]) - max(left, episode["start"])).days >= (right - left).days]
                counts[resource]["true_positive" if matches else "false_negative"] += 1
                if matches and resource not in examples:
                    event = matches[0]
                    examples[resource] = {"office_id": key, "start": event["start"].isoformat(),
                                          "end": event["end"].isoformat(),
                                          "excess": str(event["excess"]), "cost_rub": str(event["estimated_cost_rub"])}
            elif cohort == "control":
                counts[resource]["false_positive" if episodes else "true_negative"] += 1
            else:
                counts[resource][cohort + "_offices"] += 1
                counts[resource][cohort + "_flagged"] += bool(episodes)
    report = {}
    for resource, numbers in counts.items():
        positives = numbers["true_positive"] + numbers["false_negative"]
        controls = numbers["true_negative"] + numbers["false_positive"]
        report[resource] = {**{key: numbers[key] for key in ("true_positive", "false_negative", "true_negative", "false_positive")},
                            **numbers, "recall": numbers["true_positive"] / positives,
                            "false_positive_rate": numbers["false_positive"] / controls}
    return report, examples


def evaluate(path):
    began = perf_counter()
    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    with DemoArchive(path) as archive:
        if archive.manifest["dataset_id"] != DATASET_ID or archive.manifest["generator_version"] != "pei-v2-energy/1":
            raise ValueError("This evaluation labels only pei-v2-energy/1")
        by_resource = {resource: predictions(archive, resource) for resource in ("electricity", "water")}
    report, examples = score(by_resource)
    return {"dataset_id": DATASET_ID, "archive_sha256": checksum, "period": [START.isoformat(), END.isoformat()],
            "resources": report, "examples": examples, "elapsed_seconds": round(perf_counter() - began, 3)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    print(json.dumps(evaluate(parser.parse_args().archive), ensure_ascii=False, indent=2))
