"""Compare alert policies offline on the training-only development cohort."""

import argparse
import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from statistics import median

import pandas as pd
import run_replay as baseline
from prepare_training_set import digest

from rootiq.data import load_metrics
from rootiq.evaluation.alert_study import POLICIES, compare
from rootiq.evaluation.alert_study_report import render
from rootiq.evaluation.re2 import metric_services
from rootiq.evaluation.splits import canonical_json
from rootiq.replay import replay_protocol

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path("reports/generated/alert_study")


def score(root, records):
    """Verify the original event stream and finish every policy before using labels."""
    runs = {p.name: [] for p in POLICIES}
    starts = {}
    original = []
    for key, checksum in records.items():
        path = root / "data/blind" / key / "metrics.parquet"
        data = load_metrics(path)
        if digest(path) != checksum:
            raise ValueError("Development telemetry changed during analysis.")
        starts[key] = data.index[0]
        for policy, run, raw in compare(key, data):
            if policy == POLICIES[0]:
                original.append({**run, "metrics_sha256": checksum})
            runs[policy.name].append({**run, "raw_alerts": raw})
    batch = {
        "schema_version": 1,
        "scope": "development",
        "protocol": replay_protocol(),
        "runs": original,
    }
    if canonical_json(batch).encode() != (root / baseline.OUTPUT / "replay.json").read_bytes():
        raise ValueError("Current policy differs from the saved development replay.")
    return runs, starts


def blind_events(runs):
    """Keep triggers and ranking outcomes without repeating full charts for each variant."""
    for name, batch in runs.items():
        for run in batch:
            for event in run["events"]:
                item = {"policy": name, "incident_id": run["incident_id"], **event}
                if event["kind"] == "diagnosis":
                    result = item.pop("result")
                    item["outcome"] = result["outcome"]
                    item["ranks"] = {s["service"]: s["rank"] for s in result["services"]}
                yield item


def measure(name, number, run, start, label):
    key = run["incident_id"]
    row = baseline.evaluate(run, start, label)
    injection = baseline.injection_offset(start, label[1])
    reports = {e["alert_id"]: e for e in run["events"] if e["kind"] == "diagnosis"}
    matched = reports.get(row["matched_alert"])
    row.update(
        policy=name,
        recording=number,
        raw_alerts=run["raw_alerts"],
        grouped=run["raw_alerts"] - row["alerts"],
        pending=row["alerts"] - row["diagnoses"],
        abstained=sum(e["result"]["outcome"] == "abstained" for e in reports.values()),
        eligible_s=baseline.early_exposure([run], {key: start}, {key: label}),
        matched_outcome=matched["result"]["outcome"]
        if matched
        else ("pending" if row["matched_alert"] else "missed"),
        root_triggered=False,
    )
    triggers = []
    for event in run["events"]:
        if event["kind"] != "alert":
            continue
        services = metric_services(event["signals"])
        if event["alert_id"] == row["matched_alert"]:
            row["root_triggered"] = label[2] in services.values()
        if event["second"] > injection:
            continue
        for metric, signal in event["signals"].items():
            center = signal["reference_median"]
            change = min(abs(v - center) for v in signal["bin_medians"])
            triggers.append(
                {
                    "policy": name,
                    "recording": number,
                    "dataset": row["dataset"],
                    "alert_id": event["alert_id"],
                    "second": event["second"],
                    "service": services[metric],
                    "metric": metric,
                    "direction": signal["direction"],
                    "reference": center,
                    "threshold": signal["threshold"],
                    "minimum_shift": change,
                    "signals_in_alert": len(services),
                }
            )
    return row, triggers


def summarize(name, rows):
    seconds = sum(r["eligible_s"] for r in rows)
    early = sum(r["early_alerts"] for r in rows)
    delays = [r["alert_delay_s"] for r in rows if r["alert_delay_s"] is not None]
    ready = [r["diagnosis_delay_s"] for r in rows if r["diagnosis_delay_s"] is not None]
    totals = ("raw_alerts", "alerts", "grouped", "pending", "abstained", "straddling_alerts")
    return {
        "policy": name,
        "incidents": len(rows),
        **{field: sum(r[field] for r in rows) for field in totals},
        "eligible_s": seconds,
        "early_alerts": early,
        "early_per_hour": early * 3600 / seconds if seconds else None,
        "recordings_with_early": sum(r["early_alerts"] > 0 for r in rows),
        "matched": len(delays),
        "missed": len(rows) - len(delays),
        "matched_pending": sum(r["matched_outcome"] == "pending" for r in rows),
        "matched_abstained": sum(r["matched_outcome"] == "abstained" for r in rows),
        "median_alert_s": median(delays) if delays else None,
        "max_alert_s": max(delays, default=None),
        "median_diagnosis_s": median(ready) if ready else None,
        "root_triggered": sum(r["root_triggered"] for r in rows),
        "root_first": sum(r["root_rank"] == 1 for r in rows),
    }


def run(root, *, verify_only=False):
    records, labels = baseline.inputs(root)
    runs, starts = score(root, records)
    output = root / OUTPUT
    if not verify_only:
        output.mkdir(parents=True, exist_ok=True)

    def publish(name, content):
        path = output / name
        payload = content.encode("utf-8")
        if verify_only:
            if path.read_bytes() != payload:
                raise ValueError(f"{name} differs from recomputed study.")
        else:
            path.write_bytes(payload)

    events = "".join(
        json.dumps(e, sort_keys=True, allow_nan=False) + "\n" for e in blind_events(runs)
    )
    publish("events.jsonl", events)
    rows, triggers, comparison, cohorts = [], [], [], []
    for name, batch in runs.items():
        cases = []
        for number, recording in enumerate(batch, 1):
            key = recording["incident_id"]
            case, signals = measure(name, number, recording, starts[key], labels[key])
            cases.append(case)
            triggers.extend(signals)
        rows.extend(cases)
        comparison.append(summarize(name, cases))
        for dataset in sorted({c["dataset"] for c in cases}):
            subset = [c for c in cases if c["dataset"] == dataset]
            cohorts.append({"dataset": dataset, **summarize(name, subset)})

    current = [s for s in triggers if s["policy"] == POLICIES[0].name]
    counts = Counter((s["metric"], s["direction"]) for s in current)
    summary = {
        "scope": "development",
        "protocol": replay_protocol(),
        "match_seconds": baseline.MATCH_SECONDS,
        "inputs": records,
        "policies": [asdict(p) for p in POLICIES],
        "comparison": comparison,
        "current_early_signals": [
            {"metric": metric, "direction": direction, "alerts": count}
            for (metric, direction), count in sorted(
                counts.items(), key=lambda item: (-item[1], item[0])
            )
        ],
    }
    publish("summary.json", canonical_json(summary))
    for name, table in (
        ("comparison", comparison),
        ("incidents", rows),
        ("early_triggers", triggers),
        ("cohorts", cohorts),
    ):
        publish(name + ".csv", pd.DataFrame(table).to_csv(index=False, lineterminator="\n"))
    publish("index.html", render(summary, rows, cohorts))
    return comparison


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true", help="Compare without writing.")
    args = parser.parse_args()
    results = run(ROOT, verify_only=args.verify_only)
    columns = [
        "policy",
        "alerts",
        "early_alerts",
        "early_per_hour",
        "missed",
        "median_alert_s",
        "max_alert_s",
        "median_diagnosis_s",
        "root_triggered",
        "root_first",
    ]
    print(pd.DataFrame(results)[columns].to_string(index=False))
    print("Development only. No change to the deployed detector.")
    print("Verified all study files." if args.verify_only else ROOT / OUTPUT / "index.html")
