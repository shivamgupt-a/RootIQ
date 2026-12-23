"""Verify both completed final runs offline without creating or replacing any records."""

import argparse
import csv
import json
from math import floor
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import run_re2_diagnosis as diagnosis
import run_re2_test as re2
from prepare_re2_validation_set import require_record
from prepare_test_set import PLAN_PATH, REGISTRY_PATH, test_plan
from prepare_training_set import digest, read_json, training_plan
from prepare_training_set import prepare as prepare_training
from prepare_validation_set import prepare as prepare_validation
from prepare_validation_set import prepare_holdout, validation_plan
from run_test_evaluation import (
    PREDICTIONS_PATH,
    evaluate_predictions,
    predict_statistical,
    summarize,
    write_report,
)

from rootiq.data import load_metrics
from rootiq.diagnosis_report import write_reports

ROOT = Path(__file__).resolve().parents[1]


def replay_re1(root, plan, registry):
    """Recompute both candidates from blind telemetry before comparing the complete batch."""
    provenance = {
        "plan_sha256": digest(root / PLAN_PATH),
        "registry_sha256": digest(root / REGISTRY_PATH),
    }
    predictions = []
    for case in registry["cases"]:
        identifier = case["incident_id"]
        relative = f"data/blind/{identifier}/metrics.parquet"
        frame = load_metrics(root / relative)
        if digest(root / relative) != registry["file_sha256"][relative]:
            raise ValueError("RE1 metrics changed during verification.")
        onset = pd.Timestamp(case["inject_time"], unit="s", tz="UTC")
        for candidate, protocol in (
            (plan["primary"], plan["selected_protocol"]),
            (plan["comparison"], plan["default_protocol"]),
        ):
            prediction = predict_statistical(frame, onset, protocol)
            predictions.append({"incident_id": identifier, "candidate": candidate, **prediction})

    require_record(root / PLAN_PATH, plan, create=False)
    require_record(root / REGISTRY_PATH, registry, create=False)
    batch = {"provenance": provenance, "predictions": predictions}
    require_record(root / PREDICTIONS_PATH, batch, create=False)
    return predictions


def render_re1(output, root, plan, predictions, rows, result):
    """Reconstruct the frozen runner's six exports independently of its cached input."""
    groups = summarize(rows, ["candidate", "scenario_group"])
    misses = rows.loc[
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
    budget = floor(int(result.iloc[0].incidents) * plan["alert_budget_fraction"])
    summary = {
        "plan": plan,
        "registry_sha256": digest(root / REGISTRY_PATH),
        "predictions_sha256": digest(root / PREDICTIONS_PATH),
        "alert_budget_checks": budget,
        "results": result.to_dict("records"),
    }
    rows.to_csv(output / "incident_results.csv", index=False)
    groups.to_csv(output / "scenario_results.csv", index=False)
    misses.to_csv(output / "misses.csv", index=False)
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8"
    )
    (output / "predictions.jsonl").write_text(
        "".join(json.dumps(row, allow_nan=False) + "\n" for row in predictions), encoding="utf-8"
    )
    write_report(output, result, groups, misses, budget)


def export_content(path):
    text = path.read_text(encoding="utf-8")
    # RE1's locked batch sorts keys, so a rerun can reorder JSON keys and CSV columns.
    if path.name == "incident_results.csv":
        rows = csv.DictReader(text.splitlines(), strict=True)
        return sorted(rows.fieldnames or []), list(rows)
    if path.suffix == ".jsonl":
        return [
            json.dumps(json.loads(line), sort_keys=True, allow_nan=False)
            for line in text.splitlines()
        ]
    return text


def check_exports(root, relative, writer, *args):
    """Render into private scratch space. Ignore platform line endings in text exports."""
    actual = root / relative
    if not actual.is_dir():
        raise FileNotFoundError(f"Missing report directory: {relative}")
    scratch = root / ".cache"
    scratch.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=scratch) as directory:
        expected = Path(directory)
        writer(expected, *args)
        files = {p.name for p in expected.iterdir()}
        found = {
            p.name for p in actual.iterdir() if p.suffix in {".html", ".csv", ".json", ".jsonl"}
        }
        if not files or files != found:
            raise ValueError(f"Unexpected file set in {relative}: {sorted(files ^ found)}")
        for name in sorted(files):
            path = actual / name
            if (
                path.is_symlink()
                or not path.is_file()
                or (export_content(path) != export_content(expected / name))
            ):
                raise ValueError(f"Report differs from verified results: {relative / name}")
    print(f"Verified {len(files)} files in {relative}.")


def verify_re1(root, *, reports=False):
    prepare_training(root, *training_plan(root), verify_only=True)
    prepare_validation(root, *validation_plan(root), verify_only=True)
    plan, assignments = test_plan(root)
    registry = prepare_holdout(root, plan, assignments, "test", PLAN_PATH, verify_only=True)
    predictions = replay_re1(root, plan, registry)
    cases = {case["incident_id"]: case for case in registry["cases"]}
    rows = evaluate_predictions(predictions, cases, plan)
    result = summarize(rows, "candidate")
    if reports:
        check_exports(
            root,
            Path("reports/generated/test_evaluation"),
            render_re1,
            root,
            plan,
            predictions,
            rows,
            result,
        )
    return result


def audit_partitions(root):
    """Check reuse across the six verified registries without loading telemetry again."""
    ids, hashes = set(), set()
    scenarios = {}
    for dataset, prefix in (("RE1", ""), ("RE2", "re2_")):
        seen = set()
        for partition in ("training", "validation", "test"):
            registry = read_json(root / "data/private" / f"{prefix}{partition}_set.json")
            groups = set()
            for case in registry["cases"]:
                identifier = case["incident_id"]
                checksum = registry["file_sha256"][f"data/blind/{identifier}/metrics.parquet"]
                if identifier in ids or checksum in hashes:
                    raise ValueError(
                        "Repeated incident ID or metric file in evaluation registries."
                    )
                ids.add(identifier)
                hashes.add(checksum)
                groups.add((case["root_cause_service"], case["fault"]))
            if groups & seen:
                raise ValueError(f"{dataset} scenario crosses partition boundaries.")
            seen.update(groups)
            scenarios[dataset, partition] = groups

    # Same application, separate experiments. Names can recur across datasets.
    test = scenarios["RE2", "test"]
    overlap = test & scenarios["RE1", "training"]
    print(f"Verified {len(ids)} distinct IDs and metric file hashes. No within-dataset overlap.")
    print(f"RE2 test combinations also in RE1 training: {len(overlap)}/{len(test)}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reports", action="store_true", help="Also verify saved test and diagnosis exports"
    )
    args = parser.parse_args()
    results = verify_re1(ROOT, reports=args.reports)
    print(f"Verified {results.incidents.sum()} RE1 predictions.")
    print(results.to_string(index=False))
    summary, tables = re2.run(ROOT, verify_only=True)
    if args.reports:
        check_exports(ROOT, re2.REPORT_PATH, re2.report, summary, tables)
        reports = diagnosis.build_reports(ROOT, summary, tables)
        check_exports(ROOT, diagnosis.REPORT_PATH, write_reports, reports)
    overall = summary["overall"]
    print(
        f"Verified {summary['ranking_rows']} RE2 service rankings. "
        f"Top-1 {overall['top_1']}/{overall['incidents']}, MRR {overall['mrr']:.3f}."
    )
    audit_partitions(ROOT)


if __name__ == "__main__":
    main()
