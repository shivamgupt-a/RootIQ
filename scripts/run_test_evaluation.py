"""Evaluate the frozen statistical detector and its original baseline on the test split."""

import json
from math import floor
from pathlib import Path

import pandas as pd
from prepare_test_set import PLAN_PATH, REGISTRY_PATH, test_plan
from prepare_training_set import digest, publish_json, read_json
from prepare_validation_set import prepare_holdout
from run_training_comparison import evaluate, match_coverage

from rootiq.data import load_metrics
from rootiq.detection import DetectorConfig, StatisticalDetector
from rootiq.detection.statistical import json_safe_records
from rootiq.evaluation.windows import incident_windows
from rootiq.ranking import rank_services

ROOT = Path(__file__).resolve().parents[1]
PREDICTIONS_PATH = Path("data/private/splits/test_predictions_v1.json")


def predict_statistical(frame, onset, protocol):
    """Apply the statistical branch of the validation experiment."""
    config = DetectorConfig(**protocol["detector"])
    reference, normal, post = match_coverage(incident_windows(frame, onset, protocol), config)
    detector = StatisticalDetector(config).fit(reference)
    quiet, active = detector.score(normal), detector.score(post)
    ranking = rank_services(active)
    availability = active.scores.notna().T.groupby(active.metric_evidence.component).any()
    ranking["coverage"] = ranking.service.map(availability.mean(axis=1))
    return {
        "method": "statistical",
        "ranking": json_safe_records(
            ranking[["service", "score", "coverage", "first_confirmation_utc"]]
        ),
        "normal_alert_bins": int(quiet.confirmed.any(axis=1).sum()),
        "normal_bins": len(quiet.confirmed),
        "post_bins": len(active.confirmed),
        "reference_bins": len(detector.completed_bins(reference, detector.reference_end)),
    }


def frozen_predictions(plan, registry):
    path = ROOT / PREDICTIONS_PATH
    provenance = {
        "plan_sha256": digest(ROOT / PLAN_PATH),
        "registry_sha256": digest(ROOT / REGISTRY_PATH),
    }
    if path.exists():
        saved = read_json(path)
        if saved["provenance"] != provenance:
            raise ValueError("Saved test predictions belong to different evaluation inputs.")
        print("Reusing the locked test predictions.")
        return saved["predictions"]

    predictions = []
    for case in registry["cases"]:
        identifier = case["incident_id"]
        relative = f"data/blind/{identifier}/metrics.parquet"
        frame = load_metrics(ROOT / relative)
        if digest(ROOT / relative) != registry["file_sha256"][relative]:
            raise ValueError("Blind test telemetry changed during scoring.")
        onset = pd.Timestamp(case["inject_time"], unit="s", tz="UTC")
        for kind, candidate in [("selected", plan["primary"]), ("default", plan["comparison"])]:
            prediction = predict_statistical(frame, onset, plan[f"{kind}_protocol"])
            predictions.append({"incident_id": identifier, "candidate": candidate, **prediction})

    if test_plan(ROOT)[0] != plan or provenance["registry_sha256"] != digest(ROOT / REGISTRY_PATH):
        raise ValueError("Test evaluation inputs changed during scoring.")
    saved = publish_json(path, {"provenance": provenance, "predictions": predictions})
    if saved != {"provenance": provenance, "predictions": predictions}:
        raise ValueError("The existing locked predictions differ from this run.")
    return predictions


def summarize(rows, groups):
    return rows.groupby(groups, sort=False, as_index=False).agg(
        incidents=("incident_id", "size"),
        root_first=("hit_at_1", "sum"),
        root_top3=("hit_at_3", "sum"),
        root_top5=("hit_at_5", "sum"),
        mrr=("rr", "mean"),
        abstentions=("abstained", "sum"),
        top_ties=("top_tie", "sum"),
        alerting_checks=("normal_alert", "sum"),
        alerted_bins=("normal_alert_bins", "sum"),
        normal_bins=("normal_bins", "sum"),
        service_bin_coverage=("mean_candidate_coverage", "mean"),
    )


def evaluate_predictions(predictions, cases, plan):
    candidates = [plan["primary"], plan["comparison"]]
    pairs = {(row["incident_id"], row["candidate"]) for row in predictions}
    if pairs != {(identifier, candidate) for identifier in cases for candidate in candidates} or (
        len(pairs) != len(predictions)
    ):
        raise ValueError("Expected one prediction per incident and frozen candidate.")
    for index in range(0, len(predictions), 2):
        first, second = predictions[index : index + 2]
        if any(
            first[key] != second[key]
            for key in (
                "incident_id",
                "reference_bins",
                "normal_bins",
                "post_bins",
            )
        ) or {r["service"]: r["coverage"] for r in first["ranking"]} != {
            r["service"]: r["coverage"] for r in second["ranking"]
        }:
            raise ValueError("The paired test runs must use identical windows and coverage.")
    rows = pd.DataFrame([evaluate(row, cases[row["incident_id"]]) for row in predictions])
    rows["hit_at_5"] = rows.root_rank.le(5)
    return rows


def write_report(output, summary, scenarios, errors, budget):
    current = summary.iloc[0]
    checks = int(current.alerting_checks)
    budget_text = "met the validation alert budget" if checks <= budget else "exceeded the budget"
    html = (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>RootIQ final test evaluation</title>"
        "<style>body{font:16px/1.55 system-ui;max-width:1160px;margin:auto;padding:24px;"
        "color:#20394b}table{border-collapse:collapse;width:100%}td,th{padding:.45rem;"
        "text-align:right;border-bottom:1px solid #dce5e9}thead{background:#edf5f7}"
        ".scroll{overflow-x:auto}a{color:#086878}</style>"
        "<h1>RootIQ final test evaluation</h1>"
        f"<p>The selected detector ranked the injected service first in {current.root_first} of "
        f"{current.incidents} incidents. It alerted during {checks} pre-injection checks "
        f"and {budget_text} of {budget} checks.</p>"
        "<p>The 25 test incidents cover five held-out service and fault combinations with five "
        "repetitions each. Both settings fit a four-minute reference from each incident, "
        "score a separate pre-injection minute and rank services in the five minutes after a "
        "known injection time. Pre-injection alerts are an operational proxy.</p>"
        '<div class="scroll">'
        + summary.to_html(index=False, border=0, float_format="{:.3f}".format)
        + "</div><h2>Results by scenario</h2>"
        '<div class="scroll">'
        + scenarios.to_html(index=False, border=0, float_format="{:.3f}".format)
        + "</div><h2>Selected detector misses</h2>"
        '<div class="scroll">'
        + errors.to_html(index=False, border=0, na_rep="Unavailable")
        + "</div><p>Mean reciprocal rank gives zero credit when the injected service has "
        "zero evidence. Tied positive scores use alphabetical service order. "
        "The five scenario groups define the scope of the ranking results.</p>"
        '<p><a href="incident_results.csv">Incident results</a> · '
        '<a href="scenario_results.csv">Scenario results</a> · '
        '<a href="misses.csv">Selected detector misses</a> · '
        '<a href="predictions.jsonl">Blind predictions</a> · '
        '<a href="summary.json">Results and provenance</a></p></html>'
    )
    (output / "index.html").write_text(html, encoding="utf-8")


def main():
    plan, assignments = test_plan(ROOT)
    registry = prepare_holdout(ROOT, plan, assignments, "test", PLAN_PATH, verify_only=True)
    predictions = frozen_predictions(plan, registry)
    cases = {case["incident_id"]: case for case in registry["cases"]}
    rows = evaluate_predictions(predictions, cases, plan)
    result = summarize(rows, "candidate")
    scenarios = summarize(rows, ["candidate", "scenario_group"])
    errors = rows.loc[
        rows.candidate.eq(plan["primary"]) & ~rows.hit_at_1,
        [
            "incident_id",
            "scenario_group",
            "root_service",
            "top_candidate",
            "root_rank",
            "normal_alert",
        ],
    ]
    budget = floor(len(cases) * plan["alert_budget_fraction"])
    output = ROOT / "reports/generated/test_evaluation"
    output.mkdir(parents=True, exist_ok=True)
    rows.to_csv(output / "incident_results.csv", index=False)
    scenarios.to_csv(output / "scenario_results.csv", index=False)
    errors.to_csv(output / "misses.csv", index=False)
    (output / "predictions.jsonl").write_text(
        "".join(json.dumps(row, allow_nan=False) + "\n" for row in predictions), encoding="utf-8"
    )
    report = {
        "plan": plan,
        "registry_sha256": digest(ROOT / REGISTRY_PATH),
        "predictions_sha256": digest(ROOT / PREDICTIONS_PATH),
        "alert_budget_checks": budget,
        "results": result.to_dict("records"),
    }
    (output / "summary.json").write_text(
        json.dumps(report, indent=2, allow_nan=False), encoding="utf-8"
    )
    write_report(output, result, scenarios, errors, budget)
    print(result.to_string(index=False))
    print(output / "index.html")


if __name__ == "__main__":
    main()
