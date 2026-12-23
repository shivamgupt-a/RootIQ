"""Compare global and per-service cooldowns on the nine development recordings only."""

from pathlib import Path

import pandas as pd
import run_replay as baseline
from prepare_training_set import digest
from run_alert_study import measure, summarize

from rootiq.data import load_metrics
from rootiq.evaluation.re2 import metric_services
from rootiq.evaluation.splits import canonical_json
from rootiq.replay import _checks, _detect, _prepare, _timeline, replay_protocol

ROOT = Path(__file__).resolve().parents[1]


def service_alerts(rows, owners):
    """Run the same transition detector per service, then combine simultaneous alerts."""
    by_second = {}
    for service in sorted(set(owners.values())):
        # Keep empty checks so a signal that stops and returns is fresh again.
        stream = (
            (end, eligible, {m: s for m, s in signals.items() if owners[m] == service})
            for end, eligible, signals in rows
        )
        _, alerts = _detect(stream)
        for alert in alerts:
            second = alert["second"]
            if second in by_second:
                by_second[second]["signals"].update(alert["signals"])
            else:
                by_second[second] = alert
    return [{**by_second[t], "alert_id": f"A{i:03d}"} for i, t in enumerate(sorted(by_second), 1)]


def compare(key, data):
    """Use one set of rolling checks and one diagnosis per distinct onset."""
    metrics, elapsed, clock, medians = _prepare(key, data)
    rows = list(_checks(medians))
    checks, original = _detect(rows)
    candidate = service_alerts(rows, metric_services(metrics))
    cache = {}
    return {
        name: _timeline(key, metrics, elapsed, clock, checks, alerts, cache=cache)
        for name, alerts in (("Global", original), ("Per service", candidate))
    }


def run(root):
    records, labels = baseline.inputs(root)
    pairs, starts = {}, {}
    for key, checksum in records.items():
        path = root / "data/blind" / key / "metrics.parquet"
        data = load_metrics(path)
        if digest(path) != checksum:
            raise ValueError("Development metrics changed during the comparison.")
        starts[key] = data.index[0]
        pairs[key] = compare(key, data)
    batch = {
        "schema_version": 1,
        "scope": "development",
        "protocol": replay_protocol(),
        "runs": [{**pair["Global"], "metrics_sha256": records[k]} for k, pair in pairs.items()],
    }
    if canonical_json(batch).encode() != (root / baseline.OUTPUT / "replay.json").read_bytes():
        raise ValueError("Global cooldown differs from the saved development replay.")

    # Join the schedule only after both blind timelines are complete for every recording.
    results = []
    for number, (key, pair) in enumerate(pairs.items(), 1):
        for name, timeline in pair.items():
            count = sum(event["kind"] == "alert" for event in timeline["events"])
            run = {**timeline, "raw_alerts": count}
            row, _ = measure(name, number, run, starts[key], labels[key])
            results.append(row)
    return results


if __name__ == "__main__":
    rows = run(ROOT)
    print("Development only. Same detector, 60 s cooldown, no notification grouping.")
    columns = ["alerts", "early_alerts", "alert_delay_s", "diagnosis_delay_s", "root_rank"]
    print(pd.DataFrame(rows).set_index(["recording", "policy"])[columns].to_string())
    totals = [
        summarize(name, [r for r in rows if r["policy"] == name])
        for name in ("Global", "Per service")
    ]
    print(pd.DataFrame(totals).set_index("policy").T.to_string())
