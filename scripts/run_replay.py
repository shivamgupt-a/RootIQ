"""Replay the nine development recordings without supplying onsets to detection."""

import argparse
import json
from pathlib import Path

import pandas as pd
from prepare_re2_development_set import REGISTRY_PATH, development_cases, development_plan
from prepare_training_set import digest, read_json

from rootiq.data import load_metrics
from rootiq.diagnosis_report import STYLE
from rootiq.evaluation.development import verify_development_inputs
from rootiq.evaluation.re2_splits import SPLIT_PATH
from rootiq.evaluation.splits import canonical_json
from rootiq.replay import BIN, replay, replay_protocol

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path("reports/generated/replay")
RE1 = Path("data/private/development_set.json")
MATCH_SECONDS = 180


def inputs(root):
    """Bind both existing development cohorts to their training-only assignments."""
    if not all((root / p).is_file() for p in [SPLIT_PATH, "data/private/splits/re1_ob_v1.json"]):
        raise FileNotFoundError("Prepare both scenario splits before development replay.")
    re1, re2 = read_json(root / RE1), read_json(root / REGISTRY_PATH)
    cases = [
        ("RE2", re2, development_cases(root, development_plan(root), re2)),
        ("RE1", re1, verify_development_inputs(root, re1)),
    ]
    if [len(group) for _, _, group in cases] != [3, 6]:
        raise ValueError("Expected three RE2 and six RE1 development cases.")
    records, labels = {}, {}
    for dataset, registry, group in cases:
        for case in group:
            identifier = case["incident_id"]
            if identifier in records:
                raise ValueError("Development IDs must be unique across datasets.")
            relative = f"data/blind/{identifier}/metrics.parquet"
            if dataset == "RE2":
                source = f"data/private/raw/{case['source_case']}/metrics.parquet"
                if digest(root / source) != registry["file_sha256"][source] or not load_metrics(
                    root / source
                ).equals(load_metrics(root / relative)):
                    raise ValueError("RE2 development metrics disagree with their source.")
            records[identifier] = registry["file_sha256"][relative]
            labels[identifier] = (dataset, case["inject_time"], case["root_cause_service"])
    return records, labels


def score_blind(root, records):
    runs, starts = [], {}
    for identifier, expected in records.items():
        path = root / "data/blind" / identifier / "metrics.parquet"
        metrics = load_metrics(path)
        if digest(path) != expected:
            raise ValueError("Replay metrics changed during verification.")
        starts[identifier] = metrics.index[0]
        run = replay(identifier, metrics)
        runs.append({**run, "metrics_sha256": expected})
    return runs, starts


def injection_offset(start, injection):
    return int((pd.Timestamp(injection, unit="s", tz="UTC") - start).total_seconds())


def early_exposure(runs, starts, labels):
    """Count one bin per eligible pre-injection check, regardless of metric count."""
    seconds = 0
    for run in runs:
        key = run["incident_id"]
        offset = injection_offset(starts[key], labels[key][1])
        seconds += BIN * sum(c["second"] <= offset and c["eligible"] > 0 for c in run["checks"])
    return seconds


def evaluate(run, start, label):
    """Join labels only after blind replay. Never pick the best of several later diagnoses."""
    dataset, injection, root_service = label
    offset = injection_offset(start, injection)
    alerts = [e for e in run["events"] if e["kind"] == "alert"]
    reports = {e["alert_id"]: e for e in run["events"] if e["kind"] == "diagnosis"}
    match = next(
        (
            a
            for a in alerts
            if a["estimated_onset_s"] >= offset and a["second"] <= offset + MATCH_SECONDS
        ),
        None,
    )
    result = reports.get(match["alert_id"]) if match else None
    rank = None
    if result:
        rank = next(
            (r["rank"] for r in result["result"]["services"] if r["service"] == root_service), None
        )
    return {
        "dataset": dataset,
        "incident_id": run["incident_id"],
        "alerts": len(alerts),
        "diagnoses": len(reports),
        "early_alerts": sum(a["second"] <= offset for a in alerts),
        "straddling_alerts": sum(a["estimated_onset_s"] < offset < a["second"] for a in alerts),
        "matched_alert": match["alert_id"] if match else None,
        "alert_delay_s": match["second"] - offset if match else None,
        "diagnosis_delay_s": result["second"] - offset if result else None,
        "root_rank": rank,
    }


def render(batch):
    """Embed only the blind records. Prevent metric text from ending the JSON element."""
    template = Path(__file__).with_name("replay.html").read_text(encoding="utf-8")
    content = json.dumps(batch, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    return template.replace("__STYLE__", STYLE).replace("__DATA__", content)


def run(root, *, verify_only=False):
    records, labels = inputs(root)
    runs, starts = score_blind(root, records)
    batch = {
        "schema_version": 1,
        "scope": "development",
        "protocol": replay_protocol(),
        "runs": runs,
    }
    blind = canonical_json(batch).encode()
    rows = [evaluate(r, starts[r["incident_id"]], labels[r["incident_id"]]) for r in runs]
    summary = {
        "scope": "development",
        "match_seconds": MATCH_SECONDS,
        "incidents": len(rows),
        "matched": sum(r["matched_alert"] is not None for r in rows),
        "root_first": sum(r["root_rank"] == 1 for r in rows),
        "early_alerts": sum(r["early_alerts"] for r in rows),
        "recordings_with_early_alerts": sum(r["early_alerts"] > 0 for r in rows),
        "results": rows,
    }
    files = {
        "replay.json": blind,
        "evaluation.json": canonical_json(summary).encode(),
        "index.html": render(batch).encode(),
    }
    output = root / OUTPUT
    if not verify_only:
        output.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        if verify_only:
            if (output / name).read_bytes() != content:
                raise ValueError(f"{name} differs from the replay.")
        else:
            (output / name).write_bytes(content)
    # Keep the saved v1 records byte-compatible. Only the console needs this denominator.
    return {**summary, "eligible_early_s": early_exposure(runs, starts, labels)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true", help="Compare without writing.")
    args = parser.parse_args()
    summary = run(ROOT, verify_only=args.verify_only)
    print(pd.DataFrame(summary["results"]).drop(columns="incident_id").to_string(index=False))
    print(
        f"Development only. {summary['matched']}/{summary['incidents']} matched alerts, "
        f"{summary['root_first']} first-place diagnoses, {summary['early_alerts']} early alerts."
    )
    seconds = summary["eligible_early_s"]
    if seconds:
        rate = summary["early_alerts"] * 3600 / seconds
        print(f"{rate:.2f} early alerts per eligible hour ({seconds} pre-injection seconds).")
    else:
        print("Early alert rate unavailable. No eligible pre-injection checks.")
    print("Verified all replay files." if args.verify_only else ROOT / OUTPUT / "index.html")


if __name__ == "__main__":
    main()
