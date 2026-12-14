"""Freeze the final evaluation plan and prepare only its assigned test incidents."""

import argparse
import json
from pathlib import Path

from prepare_training_set import digest, publish_json, read_json
from prepare_validation_set import PLAN_PATH as VALIDATION_PLAN
from prepare_validation_set import REGISTRY_PATH as VALIDATION_REGISTRY
from prepare_validation_set import holdout_assignments, prepare_holdout, validation_plan
from run_validation_selection import SCORING_FILES, point_settings

from rootiq.evaluation.splits import verified_project_split

ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = Path("data/private/splits/test_plan_v1.json")
REGISTRY_PATH = Path("data/private/test_set.json")
SELECTED_PATH = Path("data/private/splits/selected_detector_v1.json")


def test_plan(root, *, freeze=False):
    split = verified_project_split(root)
    assignments = holdout_assignments(split, "test")
    validation, _ = validation_plan(root)
    selected = read_json(root / SELECTED_PATH)
    if (
        selected["schema_version"] != 1
        or selected["dataset_revision"] != split["dataset_revision"]
        or selected["split_sha256"] != validation["split_sha256"]
        or selected["validation_plan_sha256"] != digest(root / VALIDATION_PLAN)
        or selected["validation_registry_sha256"] != digest(root / VALIDATION_REGISTRY)
        or selected["scoring_sha256"] != {path: digest(root / path) for path in SCORING_FILES}
    ):
        raise ValueError("The selected detector or scoring inputs disagree with validation.")
    method, operating_point = selected["candidate"].split("/")
    point = next(
        (
            item
            for item in validation["selection"]["operating_points"]
            if item["id"] == operating_point
        ),
        None,
    )
    if method != "statistical" or selected["method"] != method or point is None:
        raise ValueError("This test protocol expects the validation-selected statistical detector.")
    protocol, _ = point_settings(validation, point)
    if selected["window_protocol"] != protocol or selected["forest"] is not None:
        raise ValueError("The selected detector settings disagree with the frozen operating point.")

    files = (
        "scripts/prepare_test_set.py",
        "scripts/prepare_validation_set.py",
        "scripts/run_test_evaluation.py",
        "scripts/run_validation_selection.py",
    )
    plan = {
        "schema_version": 1,
        "dataset_revision": split["dataset_revision"],
        "split_sha256": validation["split_sha256"],
        "selection_sha256": digest(root / SELECTED_PATH),
        "primary": selected["candidate"],
        "selected_protocol": protocol,
        "comparison": "statistical/default",
        "default_protocol": validation["window_protocol"],
        "alert_budget_fraction": validation["selection"]["alert_budget_fraction"],
        "metrics": [
            "top1",
            "top3",
            "top5",
            "mrr",
            "abstentions",
            "top_ties",
            "alerting_checks",
            "alerted_bins",
            "service_bin_coverage",
        ],
        "reporting_groups": "five service-fault scenarios, five repetitions each",
        "source_sha256": {path: digest(root / path) for path in files},
    }
    path = root / PLAN_PATH
    if freeze and not path.exists():
        raw = root / "data/private/raw"
        if any((raw / row["source_case"] / "metrics.parquet").exists() for row in assignments):
            raise ValueError("Test files already exist. The plan must precede test acquisition.")
        publish_json(path, plan)
    if read_json(path) != plan:
        raise ValueError(
            "The frozen test plan disagrees with the selected detector or current code."
        )
    return plan, assignments


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--freeze-plan", action="store_true")
    mode.add_argument("--download-plan", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    plan, cases = test_plan(ROOT, freeze=args.freeze_plan)
    if args.freeze_plan:
        print(f"Frozen final evaluation plan at {ROOT / PLAN_PATH}")
    elif args.download_plan:
        print(
            json.dumps(
                {
                    "dataset_revision": plan["dataset_revision"],
                    "source_cases": [case["source_case"] for case in cases],
                }
            )
        )
    else:
        prepare_holdout(ROOT, plan, cases, "test", PLAN_PATH, verify_only=args.verify_only)


if __name__ == "__main__":
    main()
