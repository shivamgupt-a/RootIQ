"""Verify both completed final runs offline without creating or replacing any records."""

from pathlib import Path

import pandas as pd
from prepare_re2_validation_set import require_record
from prepare_test_set import PLAN_PATH, REGISTRY_PATH, test_plan
from prepare_training_set import digest, read_json, training_plan
from prepare_training_set import prepare as prepare_training
from prepare_validation_set import prepare as prepare_validation
from prepare_validation_set import prepare_holdout, validation_plan
from run_re2_test import run as verify_re2
from run_test_evaluation import (
    PREDICTIONS_PATH,
    evaluate_predictions,
    predict_statistical,
    summarize,
)

from rootiq.data import load_metrics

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


def verify_re1(root):
    prepare_training(root, *training_plan(root), verify_only=True)
    prepare_validation(root, *validation_plan(root), verify_only=True)
    plan, assignments = test_plan(root)
    registry = prepare_holdout(root, plan, assignments, "test", PLAN_PATH, verify_only=True)
    predictions = replay_re1(root, plan, registry)
    cases = {case["incident_id"]: case for case in registry["cases"]}
    return summarize(evaluate_predictions(predictions, cases, plan), "candidate")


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
    results = verify_re1(ROOT)
    print(f"Verified {results.incidents.sum()} RE1 predictions.")
    print(results.to_string(index=False))
    summary, _ = verify_re2(ROOT, verify_only=True)
    overall = summary["overall"]
    print(
        f"Verified {summary['ranking_rows']} RE2 service rankings. "
        f"Top-1 {overall['top_1']}/{overall['incidents']}, MRR {overall['mrr']:.3f}."
    )
    audit_partitions(ROOT)


if __name__ == "__main__":
    main()
