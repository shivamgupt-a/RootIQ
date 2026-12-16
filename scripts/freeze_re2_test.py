"""Freeze or verify RE2 final evaluation without acquiring test telemetry."""

import argparse
from pathlib import Path

import pandas as pd
from freeze_re2_validation import PLAN_PATH as VALIDATION_PLAN
from freeze_re2_validation import PROTOCOL_PATH as VALIDATION_PROTOCOL
from prepare_re2_validation_set import (
    PREDICTIONS_PATH,
    REGISTRY_PATH,
    SELECTION_PATH,
    require_record,
)
from prepare_training_set import digest, read_json
from run_re2_fusion import evaluate, summarize
from run_re2_validation import run as replay_validation

from rootiq.data import load_metrics
from rootiq.evaluation.re2 import metric_services
from rootiq.evaluation.re2_splits import SPLIT_PATH, project_split
from rootiq.evaluation.re2_test import FIELDS, check_batch, predict_metrics
from rootiq.evaluation.re2_validation import BASELINE

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL_PATH = Path("configs/re2_test_v1.json")
PLAN_PATH = Path("data/private/splits/re2_test_plan_v1.json")
PROTECTED_FILES = (
    "scripts/freeze_re2_test.py",
    "scripts/prepare_re2_validation_set.py",
    "scripts/run_re2_validation.py",
    "src/rootiq/detection/statistical.py",
    "src/rootiq/evaluation/re2_test.py",
)
VALIDATION_RECORDS = (VALIDATION_PLAN, REGISTRY_PATH, PREDICTIONS_PATH, SELECTION_PATH)


def protocol(root):
    """The validation protocol transitively pins its scorer, evaluator and dependencies."""
    validation = read_json(root / VALIDATION_PROTOCOL)
    windows = validation["windows"]
    return {
        "schema_version": 1,
        "dataset": validation["dataset"],
        "dataset_revision": validation["dataset_revision"],
        "index_sha256": validation["index_sha256"],
        "split_sha256": validation["split_sha256"],
        "validation_protocol_sha256": digest(root / VALIDATION_PROTOCOL),
        "partition": "test",
        "incidents": 18,
        "scenarios": 6,
        "repetitions_per_scenario": 3,
        "primary": BASELINE,
        "baseline": validation["selection"]["baseline"],
        "methods": [BASELINE],
        "selection": "locked_after_validation_no_reselection",
        "modalities": ["metrics"],
        "predictor": "rootiq.evaluation.re2_test.predict_metrics",
        "windows": {
            k: windows[k] for k in ("alignment", "seconds_each_side", "interval", "service_names")
        },
        "scoring": {
            k: validation["scoring"]["fusion"][k]
            for k in ("min_metric_samples", "relative_scale_floor", "scale_multiplier")
        },
        "evaluation": {
            **validation["evaluation"],
            "primary_metric": "top_1",
            "denominator": "all_assigned_incidents",
            "report": ["incident", "scenario_group", "overall"],
            "inventory": "all_services_in_metric_columns",
            "blind_fields": ["incident_id", *FIELDS],
            "predictions": "persist_complete_batch_before_label_join",
        },
        "inputs_sha256": {name: digest(root / name) for name in PROTECTED_FILES},
    }


def require_unopened(root, assignments):
    """Check for acquisition or prior results by path only, without reading test files."""
    private = root / "data/private"
    paths = [private / "raw" / row["source_case"] for row in assignments]
    paths.extend(
        [
            private / "re2_test_ids.json",
            private / "re2_test_set.json",
            private / "splits/re2_test_predictions_v1.json",
            private / "splits/re2_test_results_v1.json",
            root / "reports/generated/re2_test",
        ]
    )
    if any(path.exists() or path.is_symlink() for path in paths):
        raise ValueError("The first RE2 test plan must precede test acquisition and results.")


def check_metric_replay(root, registry, rankings):
    """Prove the reduced input set preserves the validation baseline exactly."""
    frames = []
    inventory = {}
    for case in registry["cases"]:
        identifier = case["incident_id"]
        path = Path("data/blind") / identifier / "metrics.parquet"
        metrics = load_metrics(root / path)
        if digest(root / path) != registry["file_sha256"][path.as_posix()]:
            raise ValueError("Blind validation metrics changed during replay.")
        onset = pd.Timestamp(case["inject_time"], unit="s", tz="UTC")
        inventory[identifier] = set(metric_services(metrics).values())
        frame = predict_metrics(metrics, onset)["rankings"]
        frames.append(frame.assign(incident_id=identifier))
    actual = pd.concat(frames, ignore_index=True)
    check_batch(actual, inventory)
    expected = rankings.loc[rankings.method.eq(BASELINE)]

    def comparable(frame):
        # A name seen only in logs or traces has no metric score or rank.
        scored = frame.loc[frame.score.notna() | frame["rank"].notna()]
        return scored.set_index(["incident_id", "service"])[
            ["score", "rank", "available_signals"]
        ].sort_index()

    if not comparable(actual).equals(comparable(expected)):
        raise ValueError("Metrics-only scoring failed to reproduce validation scores and ranks.")
    print(f"Matched validation for {len(actual)} incident and metric service pairs.")


def verified_selection(root):
    # Require all four previous records before calling the idempotent validation runner.
    before = {path.name: digest(root / path) for path in VALIDATION_RECORDS}
    summary, tables = replay_validation(root)
    if summary["decision"]["selected"] != BASELINE:
        raise ValueError("The selected method disagrees with the RE2 metrics test protocol.")
    check_metric_replay(root, read_json(root / REGISTRY_PATH), tables["rankings"])
    if before != {path.name: digest(root / path) for path in VALIDATION_RECORDS}:
        raise ValueError("Validation records changed during test plan verification.")
    return before


def test_plan(root, *, freeze=False):
    path = root / PLAN_PATH
    create = freeze and not path.exists()
    if not create and not path.is_file():
        raise FileNotFoundError("Missing RE2 test plan. Run --freeze-plan before acquisition.")
    contract = protocol(root)
    require_record(root / PROTOCOL_PATH, contract, create=False)
    split = project_split(root)
    assignments = [row for row in split["assignments"] if row["partition"] == "test"]
    if (
        digest(root / SPLIT_PATH) != contract["split_sha256"]
        or split["dataset_revision"] != contract["dataset_revision"]
        or len(assignments) != contract["incidents"]
        or len({row["scenario_group"] for row in assignments}) != contract["scenarios"]
    ):
        raise ValueError("The RE2 test cohort disagrees with the reviewed protocol.")
    if create:
        require_unopened(root, assignments)
    records = verified_selection(root)
    if protocol(root) != contract or digest(root / SPLIT_PATH) != contract["split_sha256"]:
        raise ValueError("RE2 test inputs changed during verification.")
    require_record(root / PROTOCOL_PATH, contract, create=False)
    plan = {
        "schema_version": 1,
        "purpose": "re2_final_test_only",
        "dataset_revision": contract["dataset_revision"],
        "split_sha256": contract["split_sha256"],
        "protocol_sha256": digest(root / PROTOCOL_PATH),
        "validation_sha256": records,
        "primary": contract["primary"],
        "assignments": assignments,
    }
    if create:
        require_unopened(root, assignments)
    require_record(path, plan, create=create)
    return plan


def evaluate_test(plan, cases, rankings, inventory):
    """Evaluate a persisted blind batch only against the verified test roster."""
    expected = {row["source_case"]: row for row in plan["assignments"]}
    if (
        plan["purpose"] != "re2_final_test_only"
        or plan["primary"] != BASELINE
        or len(plan["assignments"]) != 18
        or len(expected) != 18
        or any(row["partition"] != "test" for row in expected.values())
        or len(cases) != 18
        or {case["source_case"] for case in cases} != expected.keys()
        or {case["incident_id"] for case in cases} != inventory.keys()
        or any(case.get(k) != v for case in cases for k, v in expected[case["source_case"]].items())
    ):
        raise ValueError("Expected the exact frozen RE2 test assignments and blind IDs.")
    check_batch(rankings, inventory)
    results = evaluate(rankings, cases, methods=(BASELINE,))
    return {
        "incident_results": results.drop(columns="rr_change"),
        "scenario_results": summarize(results, ["scenario_group"]).drop(
            columns=["better", "worse"]
        ),
        "overall": summarize(results, ["method"]).drop(columns=["better", "worse"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze-plan", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    plan = test_plan(ROOT, freeze=args.freeze_plan)
    print(f"Verified RE2 final test plan for {len(plan['assignments'])} incidents.")
    print(f"Selected method and baseline: {plan['primary']} (one evaluation).")
    print(f"Protocol SHA-256 {plan['protocol_sha256']}")
    print(f"Local plan SHA-256 {digest(ROOT / PLAN_PATH)}")
    print("Validation replay matched. No RE2 test telemetry read or test scores produced.")


if __name__ == "__main__":
    main()
