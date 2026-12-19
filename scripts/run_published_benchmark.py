"""Paired RE3 benchmark. Freeze the comparison before acquiring Sock Shop metrics."""

import argparse
import json
import re
from pathlib import Path
from uuid import uuid4

import pandas as pd
import run_independent_replay as phase23
from prepare_re2_validation_set import require_record
from prepare_training_set import digest, read_json
from run_replay import MATCH_SECONDS, evaluate

from rootiq.data import load_metrics
from rootiq.diagnosis import MIN_SAMPLES, WINDOW
from rootiq.evaluation.published import METHODS, outcome, rank_alerts, rank_window, summarize

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = Path("configs/published_benchmark_v1.json")
PRIVATE = Path("data/private/splits/published_benchmark_v1")
OUTPUT = Path("reports/generated/published_benchmark")
SOURCES = (
    phase23.PUBLIC,
    Path("src/rootiq/evaluation/published.py"),
    Path("scripts/run_published_benchmark.py"),
)


def protocol(root):
    return {
        "version": 1,
        "revision": phase23.REVISION,
        "catalogue_sha256": phase23.INDEX,
        "cohorts": {"RE3-SS": "new, all 30", "RE3-OB": "previously inspected, all 30"},
        "reference": "https://github.com/phamquiluan/RCAEval/tree/1.0.0/RCAEval/e2e",
        "methods": list(METHODS),
        "scoring": "N-Sigma StandardScaler, BARO RobustScaler. Max signed scaled observation.",
        "primary": "Same observed metrics and raw units. Supplied onset, no BARO detector.",
        "sensitivity": "RCAEval constant-column filter in both windows and memory divided by 1e6",
        "aggregation": "Max per service, positive scores only. Ties get last occupied rank.",
        "window_each_side_s": WINDOW,
        "minimum_observations_each_side": MIN_SAMPLES,
        "automatic": "Shared current detector. All completed diagnoses scored before matching.",
        "match_seconds": MATCH_SECONDS,
        "known": "Separate comparison at catalog onset only after automatic batch saved.",
        "evaluation": "Top 1 primary, Top 3/5, MRR, ties, abstentions and paired Top 1 changes",
        "denominator": "All recordings per cohort and mode. Misses and unranked roots earn zero.",
        "source_sha256": {p.as_posix(): digest(root / p) for p in SOURCES},
    }


def plan(root, freeze=False):
    ob, prior_ids, excluded = phase23.plan(root)
    original = read_json(root / phase23.PRIVATE / "inputs.json")
    if original["plan_sha256"] != digest(root / phase23.PRIVATE / "plan.json"):
        raise ValueError("Unbound Online Boutique inputs.")
    index = pd.read_parquet(root / phase23.RAW / "cases.parquet").set_index("case")
    ss = index[index.dataset == "RE3-SS"].sort_index()
    if (
        len(ss) != 30
        or not ss.index.is_unique
        or ss.groupby(["root_cause_service", "fault"]).ngroups != 9
        or any(not re.fullmatch(r"re3ss_[a-z-]+_f[1-4]_[1-4]", c) for c in ss.index)
    ):
        raise ValueError("Invalid Sock Shop cohort.")
    folder = root / PRIVATE
    path = folder / "plan.json"
    new = freeze and not path.exists()
    if new and (
        folder.exists()
        or (root / OUTPUT).exists()
        or any((root / phase23.RAW / c).exists() for c in ss.index)
    ):
        raise ValueError("Cannot freeze after exposure or loss of the original plan.")
    require_record(root / PUBLIC, protocol(root), create=new)
    fresh = {name: "inc_" + uuid4().hex for name in ss.index} if new else read_json(path)["ids"]
    old_ids, _ = phase23.prior_inventory(root, index)
    if (
        set(fresh) != set(ss.index)
        or len(set(fresh.values())) != len(ss)
        or (old_ids | set(prior_ids.values())).intersection(fresh.values())
        or any(not re.fullmatch(r"inc_[a-f0-9]{32}", k) for k in fresh.values())
    ):
        raise ValueError("Invalid benchmark IDs.")
    if new:
        folder.mkdir(parents=True)
    require_record(
        path,
        {
            "ids": fresh,
            "protocol_sha256": digest(root / PUBLIC),
            "prior_inputs_sha256": digest(root / phase23.PRIVATE / "inputs.json"),
            "prior_events_sha256": digest(root / phase23.PRIVATE / "events.json"),
        },
        create=new,
    )
    return pd.concat([ob, ss]), prior_ids | fresh, excluded, original["metrics"]


def load_checked(path, expected):
    frame = load_metrics(path)
    if digest(path) != expected:
        raise ValueError("Benchmark input changed.")
    return frame


def score_automatic(inputs, prior):
    """Only opaque keys and measurements reach the scorers. No injection schedule."""
    batch = {}
    for i, (key, (path, expected)) in enumerate(sorted(inputs.items()), 1):
        frame = load_checked(path, expected)
        run = phase23.blind_pair(key, frame)
        if key in prior and run != prior[key]:
            raise ValueError("Replay differs from the frozen Phase 23 events.")
        ranks = rank_alerts(frame.drop(columns=run["excluded"]), run)
        batch[key] = {
            "start": run["start"],
            "excluded": run["excluded"],
            "events": run["events"],
            "rankings": ranks,
        }
        if i % 10 == 0:
            print(f"Scored {i}/{len(inputs)} automatic recordings.", flush=True)
    return batch


def score_known(inputs, automatic, schedule):
    predictions = {}
    for key, (path, expected) in sorted(inputs.items()):
        frame = load_checked(path, expected).drop(columns=automatic[key]["excluded"])
        predictions[key] = rank_window(frame, pd.Timestamp(schedule[key], unit="s", tz="UTC"))
    return predictions


def evaluate_batch(automatic, known, labels):
    if not labels or set(automatic) != set(labels) or set(known) != set(labels):
        raise ValueError("Incomplete prediction batch.")
    rows = []
    for key, case in sorted(labels.items()):
        run = automatic[key]
        service = case.root_cause_service
        match = evaluate(
            {"incident_id": key, "events": run["events"]},
            pd.Timestamp(run["start"]),
            (case.dataset, case.inject_time, service),
        )
        selected = run["rankings"].get(match["matched_alert"])
        if match["diagnosis_delay_s"] is not None and selected is None:
            raise ValueError("Missing matched prediction.")
        if selected is not None and selected["RootIQ"].get(service) != match["root_rank"]:
            raise ValueError("Replay rank changed.")
        for mode, result in (("Automatic", selected), ("Known", known[key])):
            if result is None and mode == "Known":
                raise ValueError("Missing known-onset prediction.")
            if result is not None and (
                set(result) != set(METHODS)
                or any(set(r) != set(result["RootIQ"]) for r in result.values())
            ):
                raise ValueError("Methods must share the service inventory.")
            for method in METHODS:
                rows.append(
                    {
                        "incident_id": key,
                        "dataset": case.dataset,
                        "mode": mode,
                        "method": method,
                        "service": service,
                        "fault": case.fault,
                        "repetition": int(case.repetition),
                        "excluded_columns": len(run["excluded"]),
                        "rootiq_rank": result["RootIQ"].get(service) if result else None,
                        **outcome(result[method] if result else None, service),
                    }
                )

    def aggregate(fields):
        groups = {}
        for row in rows:
            group = tuple(row[k] for k in fields)
            groups.setdefault(group, []).append(row)
        return [
            {**dict(zip(fields, k, strict=True)), **summarize(groups[k])} for k in sorted(groups)
        ]

    return {
        "overall": aggregate(["dataset", "mode", "method"]),
        "scenarios": aggregate(["dataset", "mode", "service", "fault", "method"]),
        "incidents": rows,
    }


def run(root, verify_only=False):
    cases, ids, excluded, original = plan(root)
    folder = root / PRIVATE
    files = [folder / f"{s}.json" for s in ("inputs", "automatic", "known", "results")]

    def record(i, data):
        allow = not verify_only and not any(p.exists() for p in files[i + 1 :])
        require_record(files[i], data, create=allow)

    inputs = phase23.prepare(root, cases, ids, excluded)
    prior = read_json(root / phase23.PRIVATE / "events.json")
    replay = {r["incident_id"]: r for r in prior["runs"]}
    if (
        prior["inputs_sha256"] != digest(root / phase23.PRIVATE / "inputs.json")
        or set(replay) != set(original)
        or len(replay) != 30
        or any(inputs[k][1] != v for k, v in original.items())
    ):
        raise ValueError("Online Boutique records changed.")
    record(
        0,
        {
            "plan_sha256": digest(folder / "plan.json"),
            "hashes": {k: v for k, (_, v) in inputs.items()},
        },
    )
    automatic = score_automatic(inputs, replay)
    record(1, {"inputs_sha256": digest(files[0]), "predictions": automatic})
    schedule = {ids[k]: int(c.inject_time) for k, c in cases.iterrows()}
    known = score_known(inputs, automatic, schedule)
    record(2, {"automatic_sha256": digest(files[1]), "predictions": known})
    report = evaluate_batch(automatic, known, {ids[k]: c for k, c in cases.iterrows()})
    report["known_sha256"] = digest(files[2])
    record(3, report)
    from benchmark_report import publish

    publish(root / OUTPUT, report, verify_only=verify_only)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--freeze", action="store_true")
    modes.add_argument("--download-plan", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.freeze or args.download_plan:
        cases, _, _, _ = plan(ROOT, freeze=args.freeze)
        if args.download_plan:
            names = list(cases.index[cases.dataset == "RE3-SS"])
            print(json.dumps({"dataset_revision": phase23.REVISION, "source_cases": names}))
        else:
            print("Verified frozen 60-recording benchmark protocol.")
    else:
        results = run(ROOT, args.verify_only)
        print(pd.DataFrame(results["overall"]).to_string(index=False))
        print(ROOT / OUTPUT / "index.html")
