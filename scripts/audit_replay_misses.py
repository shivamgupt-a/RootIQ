"""Inspect fresh signals during cooldown after the frozen RE3-OB evaluation."""

import pandas as pd
from prepare_training_set import digest, read_json
from run_independent_replay import PRIVATE, RAW, ROOT, plan
from run_replay import MATCH_SECONDS

from rootiq.data import load_metrics
from rootiq.replay import COOLDOWN, SUPPORT, _checks, _prepare


def blocked_signals(key, frame, events, injection):
    """Trace newly qualifying metrics inside the original global cooldown."""
    medians = _prepare(key, frame)[-1]
    alerts = {e["second"]: e for e in events if e["kind"] == "alert"}
    previous, last = {}, None
    for second, _, signals in _checks(medians):
        fresh = [m for m, s in signals.items() if previous.get(m) != s["direction"]]
        previous = {m: s["direction"] for m, s in signals.items()}
        if second in alerts:
            last = second
        elif (
            last is not None
            and fresh
            and second - last < COOLDOWN
            and injection + SUPPORT <= second <= injection + MATCH_SECONDS
        ):
            yield {
                "alert_offset_s": last - injection,
                "alert_metrics": ", ".join(alerts[last]["signals"]),
                "suppressed_offset_s": second - injection,
                "new_metrics": ", ".join(fresh),
            }


def audit(root):
    cases, ids, _ = plan(root)
    folder = root / PRIVATE
    hashes = read_json(folder / "inputs.json")["metrics"]
    results = read_json(folder / "results.json")
    batch = read_json(folder / "events.json")
    if (
        digest(folder / "events.json") != results["events_sha256"]
        or digest(folder / "inputs.json") != batch["inputs_sha256"]
    ):
        raise ValueError("Changed replay records.")
    runs = {r["incident_id"]: r for r in batch["runs"]}
    names = {v: k for k, v in ids.items()}
    for row in results["incidents"]:
        if row["policy"] != "Current" or row["matched_alert"] is not None:
            continue
        key = row["incident_id"]
        name = names[key]
        path = root / RAW / name / "metrics.parquet"
        frame = load_metrics(path)
        if digest(path) != hashes[key]:
            raise ValueError("Changed recording.")
        case = cases.loc[name]
        run = runs[key]
        frame = frame.drop(columns=run["excluded"])
        for entry in blocked_signals(key, frame, run["events"], case.inject_time - case.time_start):
            yield {
                "service": case.root_cause_service,
                "fault": case.fault,
                "repeat": case.repetition,
                **entry,
            }


if __name__ == "__main__":
    print("Post-hoc audit of misses only. No alternative policy was scored.")
    print(pd.DataFrame(audit(ROOT)).to_string(index=False))
