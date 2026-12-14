"""Score the frozen candidate grid on validation and save the selected detector."""

import json
from math import floor
from pathlib import Path
from uuid import uuid4

import pandas as pd
from prepare_training_set import digest, publish_json
from prepare_validation_set import PLAN_PATH, REGISTRY_PATH, prepare, validation_plan
from run_training_comparison import evaluate, predict

from rootiq.data import load_metrics
from rootiq.evaluation.selection import select_candidate

ROOT = Path(__file__).resolve().parents[1]
SCORING_FILES = (
    "scripts/run_training_comparison.py",
    "src/rootiq/data/metrics.py",
    "src/rootiq/data/schema.py",
    "src/rootiq/detection/isolation_forest.py",
    "src/rootiq/detection/statistical.py",
    "src/rootiq/evaluation/windows.py",
    "src/rootiq/preprocessing/statistics.py",
    "src/rootiq/ranking/baselines.py",
    "requirements-lock.txt",
)


def point_settings(plan, point):
    base = plan["window_protocol"]
    detector = {
        **base["detector"],
        "threshold": point["threshold"],
        "persistence_bins": point["persistence_bins"],
    }
    return {**base, "detector": detector}, {
        **plan["forest"],
        "reference_quantile": point["reference_quantile"],
    }


def run_predictions(registry, plan, destination):
    pending = destination.with_name(f".{uuid4().hex}.jsonl")
    predictions = []
    try:
        with pending.open("x", encoding="utf-8") as stream:
            for count, case in enumerate(registry["cases"], 1):
                identifier = case["incident_id"]
                relative = f"data/blind/{identifier}/metrics.parquet"
                frame = load_metrics(ROOT / relative)
                if digest(ROOT / relative) != registry["file_sha256"][relative]:
                    raise ValueError("Blind validation measurements changed.")
                onset = pd.Timestamp(case["inject_time"], unit="s", tz="UTC")
                for point in plan["selection"]["operating_points"]:
                    protocol, forest = point_settings(plan, point)
                    for row in predict(frame, onset, protocol, forest):
                        row["candidate"] = f"{row['method']}/{point['id']}"
                        row["incident_id"] = identifier
                        stream.write(json.dumps(row, allow_nan=False) + "\n")
                        predictions.append(row)
                if count % 5 == 0:
                    print(
                        f"Scored {count}/{len(registry['cases'])} validation incidents.", flush=True
                    )
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)
    return predictions


def main():
    plan, assignments = validation_plan(ROOT)
    registry = prepare(ROOT, plan, assignments, verify_only=True)
    registry_sha256 = digest(ROOT / REGISTRY_PATH)
    scoring_sha256 = {path: digest(ROOT / path) for path in SCORING_FILES}
    output = ROOT / "reports/generated/validation_selection"
    output.mkdir(parents=True, exist_ok=True)
    predictions = run_predictions(registry, plan, output / "predictions.jsonl")
    if (
        validation_plan(ROOT)[0] != plan
        or digest(ROOT / REGISTRY_PATH) != registry_sha256
        or scoring_sha256 != {path: digest(ROOT / path) for path in SCORING_FILES}
    ):
        raise ValueError("Validation inputs changed during scoring.")
    cases = {case["incident_id"]: case for case in registry["cases"]}
    rows = pd.DataFrame([evaluate(row, cases[row["incident_id"]]) for row in predictions])
    results = rows.groupby("candidate", as_index=False).agg(
        incidents=("incident_id", "nunique"),
        root_first=("hit_at_1", "sum"),
        root_top3=("hit_at_3", "sum"),
        mrr=("rr", "mean"),
        checks_with_alerts=("normal_alert", "sum"),
        alerted_bins=("normal_alert_bins", "sum"),
        normal_bins=("normal_bins", "sum"),
        abstentions=("abstained", "sum"),
        median_processing_seconds=("processing_seconds", "median"),
    )
    expected = 2 * len(plan["selection"]["operating_points"])
    if (
        len(results) != expected
        or rows.duplicated(["candidate", "incident_id"]).any()
        or not results.incidents.eq(len(cases)).all()
    ):
        raise ValueError("Candidate comparison must contain one result per incident and setting.")
    results, status = select_candidate(results, plan["selection"])
    winner = results.loc[results.selected].iloc[0]
    method, point_id = winner.candidate.split("/")
    point = next(p for p in plan["selection"]["operating_points"] if p["id"] == point_id)
    protocol, forest = point_settings(plan, point)
    selected = {
        "schema_version": 1,
        "scope": "known-onset validation selection",
        "dataset_revision": plan["dataset_revision"],
        "split_sha256": plan["split_sha256"],
        "validation_plan_sha256": digest(ROOT / PLAN_PATH),
        "validation_registry_sha256": registry_sha256,
        "scoring_sha256": scoring_sha256,
        "candidate": winner.candidate,
        "status": status,
        "method": method,
        "window_protocol": protocol,
        "forest": forest if method == "isolation_forest" else None,
    }
    lock_path = ROOT / "data/private/splits/selected_detector_v1.json"
    if publish_json(lock_path, selected) != selected:
        raise ValueError("Existing detector selection differs. Preserve the frozen selection.")
    rows.to_csv(output / "incident_results.csv", index=False)
    results.to_csv(output / "candidate_results.csv", index=False)
    scenarios = rows.groupby(["candidate", "scenario_group"], as_index=False).agg(
        incidents=("incident_id", "size"),
        root_first=("hit_at_1", "sum"),
        root_top3=("hit_at_3", "sum"),
        mrr=("rr", "mean"),
        checks_with_alerts=("normal_alert", "sum"),
    )
    scenarios.to_csv(output / "scenario_results.csv", index=False)
    summary = {
        "selection": selected,
        "plan": plan["selection"],
        "results": results.to_dict("records"),
    }
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8"
    )
    status_text = (
        "The selected candidate met both targets."
        if status == "within_budget"
        else "The fallback met the top-three floor and exceeded the alert budget."
    )
    allowed = floor(len(cases) * plan["selection"]["alert_budget_fraction"])
    top3_loss = plan["selection"]["max_top3_hits_lost_vs_default_statistical"]
    report = (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>RootIQ validation selection</title>"
        "<style>body{font:16px/1.55 system-ui;max-width:1120px;margin:auto;padding:24px;"
        "color:#20394b}table{border-collapse:collapse;width:100%}td,th{padding:.5rem;"
        "text-align:right;border-bottom:1px solid #dce5e9}thead{background:#edf5f7}"
        ".scroll{overflow-x:auto}a{color:#086878}</style>"
        "<h1>RootIQ validation selection</h1>"
        f"<p>Selected <strong>{winner.candidate}</strong>. {status_text}</p>"
        f"<p>The {len(cases)} incidents span five service and fault scenarios. The harness "
        "supplied injection time. Each method fits that incident's four-minute reference, "
        "scores a separate pre-injection minute and ranks services over five minutes "
        "after injection.</p>"
        f"<p>The budget allows alerts in at most {allowed} of {len(cases)} pre-injection checks. "
        f"Eligibility allows up to {top3_loss} fewer top-three hits than the default statistical "
        "detector. "
        "Eligible candidates are ordered by top-one hits, mean reciprocal rank, alerting "
        "checks, alerted bins and candidate ID. If none meets both targets, candidates "
        "above the top-three floor are ordered by alerting checks, alerted bins, "
        "top-one hits, mean reciprocal rank and candidate ID.</p>"
        '<div class="scroll">'
        + results.to_html(index=False, border=0, float_format="{:.3f}".format)
        + "</div>"
        '<p><a href="candidate_results.csv">Candidates</a> · '
        '<a href="scenario_results.csv">Scenarios</a> · '
        '<a href="incident_results.csv">Incidents</a> · '
        '<a href="predictions.jsonl">Blind predictions</a> · '
        '<a href="summary.json">Settings and provenance</a></p></html>'
    )
    (output / "index.html").write_text(report, encoding="utf-8")
    print(results.to_string(index=False))
    print(f"Selection {winner.candidate} ({status})")
    print(output / "index.html")


if __name__ == "__main__":
    main()
