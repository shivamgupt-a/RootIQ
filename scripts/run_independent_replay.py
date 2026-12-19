"""Freeze and verify the first independent replay on the complete RE3-OB cohort."""

import argparse
import json
import re
from pathlib import Path
from uuid import uuid4

import pandas as pd
from prepare_re2_validation_set import require_record
from prepare_training_set import digest, read_json, verify_frame
from run_alert_study import measure, summarize
from run_replay import MATCH_SECONDS

from rootiq.data import load_metrics
from rootiq.evaluation.alert_study import group_notifications
from rootiq.evaluation.re2 import metric_services
from rootiq.replay import replay, replay_protocol

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = Path("configs/re3_replay_v1.json")
PRIVATE = Path("data/private/splits/re3_replay_v1")
RAW = Path("data/private/raw")
OUTPUT = Path("reports/generated/independent_replay")
REVISION = "8b6c06a7a15bcecdbf70b611a13b789c5925dc17"
INDEX = "ec0008c90d0c97076bc98370ac824c3c5a49be95d00bd6d6044ea8061861d271"
POLICIES = {"Current": 0, "Group 10m": 600}
SOURCES = (
    "requirements-lock.txt",
    "scripts/run_independent_replay.py",
    "scripts/run_alert_study.py",
    "scripts/run_replay.py",
    "scripts/prepare_training_set.py",
    "scripts/prepare_re2_validation_set.py",
    "src/rootiq/replay.py",
    "src/rootiq/diagnosis.py",
    "src/rootiq/data/metrics.py",
    "src/rootiq/data/schema.py",
    "src/rootiq/data/validation.py",
    "src/rootiq/detection/statistical.py",
    "src/rootiq/evaluation/alert_study.py",
    "src/rootiq/evaluation/re2.py",
    "src/rootiq/evaluation/re2_training.py",
    "src/rootiq/evaluation/re2_validation.py",
    "src/rootiq/evaluation/re2_test.py",
    "src/rootiq/evaluation/splits.py",
    "src/rootiq/preprocessing/statistics.py",
    "src/rootiq/ranking/fusion.py",
    "src/rootiq/ranking/temporal.py",
)


def protocol(root):
    return {
        "schema_version": 1,
        "dataset_revision": REVISION,
        "index_sha256": INDEX,
        "cohort": "All 30 RE3-OB cases, 10 service/fault scenarios, 3 repetitions each",
        "exclusions": "Disallow all 215 prior RE1/RE2-OB sources, IDs and metric file hashes",
        "input": "Only numeric 1 Hz metrics recognized by metric_services. Log excluded columns.",
        "missing": "No imputation. Abort on missing cases or entirely unsupported schema.",
        "detector": replay_protocol(),
        "group_seconds": POLICIES,
        "grouping": "After cooldown, keep if any metric/direction was not sent within 600 s.",
        "match_seconds": MATCH_SECONDS,
        "match": "First sent alert fully supported since injection within the inclusive deadline",
        "ranking": "Frozen metrics rule, last occupied rank for ties. Top 1 over all 30.",
        "rate": "Pre-injection notifications per pooled eligible hour including cooldown",
        "decision": "Fewer early alerts, no lost or delayed match and no lost Top 1 on any case",
        "source_sha256": {p: digest(root / p) for p in SOURCES},
    }


def prior_inventory(root, index):
    sources, ids, hashes = set(), set(), set()
    for prefix in ("", "re2_"):
        for partition in ("training", "validation", "test"):
            path = root / "data/private" / f"{prefix}{partition}_set.json"
            registry = read_json(path)
            for case in registry["cases"]:
                key, name = case["incident_id"], case["source_case"]
                ids.add(key)
                sources.add(name)
                for path in (f"data/private/raw/{name}", f"data/blind/{key}"):
                    hashes.add(registry["file_sha256"][path + "/metrics.parquet"])
    expected = set(index.index[index.dataset.isin(["RE1-OB", "RE2-OB"])])
    if sources != expected or len(sources) != 215 or len(ids) != 215:
        raise ValueError("Incomplete prior experiment inventory.")
    return ids, hashes


def plan(root, freeze=False):
    catalogue = root / RAW / "cases.parquet"
    if digest(catalogue) != INDEX:
        raise ValueError("Unexpected dataset catalogue.")
    index = pd.read_parquet(catalogue).set_index("case", verify_integrity=True)
    previous_ids, hashes = prior_inventory(root, index)
    cases = index[index.dataset == "RE3-OB"].sort_index()
    groups = cases.groupby(["root_cause_service", "fault"])
    if (
        len(cases) != 30
        or groups.ngroups != 10
        or not groups.size().eq(3).all()
        or not groups.repetition.nunique().eq(3).all()
        or any(not re.fullmatch(r"re3ob_[a-z]+_f[1-5]_[123]", name) for name in cases.index)
    ):
        raise ValueError("Expected all 30 RE3-OB recordings.")
    private = root / PRIVATE
    path = private / "plan.json"
    new = freeze and not path.exists()
    if new:
        if (
            private.exists()
            or (root / OUTPUT).exists()
            or any((root / RAW / name).exists() for name in cases.index)
        ):
            raise ValueError("Cannot freeze after exposure or loss of an existing plan.")
    require_record(root / PUBLIC, protocol(root), create=new)
    ids = {name: "inc_" + uuid4().hex for name in cases.index} if new else read_json(path)["ids"]
    if (
        set(ids) != set(cases.index)
        or len(set(ids.values())) != 30
        or previous_ids.intersection(ids.values())
        or any(not re.fullmatch(r"inc_[a-f0-9]{32}", key) for key in ids.values())
    ):
        raise ValueError("Invalid or reused incident IDs.")
    if new:
        private.mkdir(parents=True)
    record = {
        "ids": ids,
        "protocol_sha256": digest(root / PUBLIC),
        "excluded_metric_hashes": sorted(hashes),
    }
    require_record(path, record, create=new)
    return cases, ids, hashes


def prepare(root, cases, ids, excluded):
    """Check every source binding before scoring. Only opaque keys reach the scorer."""
    inputs = {}
    seen = set(excluded)
    for name, row in cases.iterrows():
        path = root / RAW / name / "metrics.parquet"
        checksum = digest(path)
        if checksum in seen:
            raise ValueError("Duplicate or previously used metric file.")
        seen.add(checksum)
        frame = load_metrics(path)
        verify_frame(frame, row)
        if not frame.index.to_series().diff().dropna().eq(pd.Timedelta(seconds=1)).all():
            raise ValueError("Unexpected cadence.")
        inputs[ids[name]] = (path, checksum)
    return inputs


def blind_pair(key, frame):
    """Derive both policies from the same detector run. Keep empty timelines too."""
    columns = []
    for column in frame:
        try:
            metric_services([column])
        except ValueError:
            continue
        columns.append(column)
    if not columns:
        raise ValueError("No supported metric columns.")
    run = replay(key, frame[columns])
    alerts = [e for e in run["events"] if e["kind"] == "alert"]
    # Retain the complete rank inventory, but avoid duplicating charts and long text.
    for event in run["events"]:
        if event["kind"] == "diagnosis":
            result = event["result"]
            event["result"] = {"services": result["services"], "outcome": result["outcome"]}
    return {
        "incident_id": key,
        "start": frame.index[0].isoformat(),
        "metrics": len(columns),
        "excluded": sorted(set(frame.columns) - set(columns)),
        "checks": run["checks"],
        "events": run["events"],
        "sent": {
            name: [a["alert_id"] for a in group_notifications(alerts, seconds)]
            for name, seconds in POLICIES.items()
        },
    }


def score(inputs):
    runs = []
    for key, (path, expected) in sorted(inputs.items()):
        frame = load_metrics(path)
        if digest(path) != expected:
            raise ValueError("Metric file changed during scoring.")
        runs.append(blind_pair(key, frame))
    return runs


def evaluate(runs, labels):
    if len(runs) != len(labels) or {r["incident_id"] for r in runs} != set(labels):
        raise ValueError("Incomplete blind batch.")
    rows, paired = [], []
    for i, run in enumerate(runs, 1):
        key = run["incident_id"]
        case = labels[key]
        pair = []
        for name in POLICIES:
            ids = set(run["sent"][name])
            events = [e for e in run["events"] if e["alert_id"] in ids]
            data = {
                "events": events,
                "incident_id": key,
                "checks": run["checks"],
                "raw_alerts": len(run["sent"]["Current"]),
            }
            label = ("RE3-OB", case.inject_time, case.root_cause_service)
            row, _ = measure(name, i, data, pd.Timestamp(run["start"]), label)
            row.update(
                service=case.root_cause_service,
                fault=case.fault,
                repetition=int(case.repetition),
                metrics=run["metrics"],
                excluded_columns=len(run["excluded"]),
            )
            rows.append(row)
            pair.append(row)
        a, b = pair
        paired.append(
            {
                "incident_id": key,
                "lost": a["matched_alert"] is not None and b["matched_alert"] is None,
                "delayed": (
                    a["matched_alert"] is not None
                    and b["matched_alert"] is not None
                    and b["alert_delay_s"] > a["alert_delay_s"]
                ),
                "lost_first": a["root_rank"] == 1 and b["root_rank"] != 1,
                "early_saved": a["early_alerts"] - b["early_alerts"],
            }
        )
    changes = {
        k: sum(p[k] for p in paired) for k in ("lost", "delayed", "lost_first", "early_saved")
    }
    passed = changes["early_saved"] > 0 and not any(
        changes[k] for k in ("lost", "delayed", "lost_first")
    )
    overall, scenarios = [], []
    for name in POLICIES:
        group = [r for r in rows if r["policy"] == name]
        overall.append(summarize(name, group))
        for service, fault in sorted({(r["service"], r["fault"]) for r in group}):
            subset = [r for r in group if (r["service"], r["fault"]) == (service, fault)]
            scenarios.append({"service": service, "fault": fault, **summarize(name, subset)})
    return {
        "overall": overall,
        "changes": changes,
        "grouping_passed": passed,
        "scenarios": scenarios,
        "incidents": rows,
        "pairs": paired,
    }


def run(root, verify_only=False):
    cases, ids, excluded = plan(root)
    folder = root / PRIVATE
    registry, events, results = [
        folder / f"{name}.json" for name in ("inputs", "events", "results")
    ]
    inputs = prepare(root, cases, ids, excluded)
    bindings = {
        "plan_sha256": digest(folder / "plan.json"),
        "metrics": {k: v[1] for k, v in inputs.items()},
    }
    require_record(
        registry, bindings, create=not (verify_only or events.exists() or results.exists())
    )
    batch = {"inputs_sha256": digest(registry), "runs": score(inputs)}
    require_record(events, batch, create=not (verify_only or results.exists()))
    # Join labels only after persisting and verifying the complete blind batch.
    labels = {ids[name]: row for name, row in cases.iterrows()}
    report = evaluate(read_json(events)["runs"], labels)
    report["events_sha256"] = digest(events)
    require_record(results, report, create=not verify_only)
    from independent_report import publish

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
        cases, _, _ = plan(ROOT, freeze=args.freeze)
        if args.download_plan:
            print(json.dumps({"dataset_revision": REVISION, "source_cases": list(cases.index)}))
        else:
            print(f"Verified frozen RE3-OB replay plan for {len(cases)} cases.")
    else:
        report = run(ROOT, args.verify_only)
        print(pd.DataFrame(report["overall"]).to_string(index=False))
        print(report["changes"], "Grouping passed:", report["grouping_passed"])
        print(ROOT / OUTPUT / "index.html")
