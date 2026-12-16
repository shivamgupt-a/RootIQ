"""Bind the reviewed RE2 protocol to this checkout before validation acquisition."""

import argparse
from dataclasses import asdict
from pathlib import Path

from prepare_re2_training_set import REGISTRY_PATH, prepare
from prepare_training_set import digest, publish_json
from run_re2_fusion import evaluate
from run_re2_temporal_graph import INPUTS, METHODS

from rootiq.evaluation.re2_splits import SPLIT_PATH, project_split
from rootiq.evaluation.re2_training import TRAINING_MINUTES
from rootiq.evaluation.re2_validation import check_predictions, decide, selection_rule
from rootiq.evaluation.splits import canonical_json
from rootiq.ranking.temporal import TemporalConfig

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL_PATH = Path("configs/re2_validation_v1.json")
PLAN_PATH = Path("data/private/splits/re2_validation_plan_v1.json")
PROTECTED_FILES = (
    *(path for path in INPUTS if path not in (REGISTRY_PATH, SPLIT_PATH)),
    "scripts/freeze_re2_validation.py",
    "scripts/prepare_re2_development_set.py",
    "src/rootiq/data/__init__.py",
    "src/rootiq/data/logs.py",
    "src/rootiq/evaluation/re2_splits.py",
    "src/rootiq/evaluation/re2_validation.py",
    "src/rootiq/evaluation/splits.py",
)


def protocol(root, split):
    """Reconstruct the public contract without any machine-specific IDs or labels."""
    return {
        "schema_version": 1,
        "dataset": "RE2-OB",
        "dataset_revision": split["dataset_revision"],
        "index_sha256": split["provenance"]["index_sha256"],
        "split_sha256": digest(root / SPLIT_PATH),
        "partition": "validation",
        "incidents": 18,
        "scenarios": 6,
        "repetitions_per_scenario": 3,
        "windows": {
            "alignment": "known_injection_time",
            "seconds_each_side": 60 * TRAINING_MINUTES,
            "interval": "start_inclusive_stop_exclusive",
            "spans": "start_inside_and_finish_by_stop",
            "call_graph": "direct_same_trace_links_within_each_window",
            "service_names": "exact",
        },
        "scoring": asdict(TemporalConfig()),
        "predictor": "run_re2_temporal_graph.predict",
        "methods": list(METHODS),
        "evaluation": {
            "unit": "incident",
            "group_by": "scenario_group",
            "metrics": ["top_1", "top_3", "top_5", "mrr", "abstained", "top_ties"],
            "ties": "last_occupied_rank",
            "unranked": "zero_credit_for_missing_or_nonpositive_root",
            "abstain": "no_positive_score",
            "mrr_comparison": "exact_reciprocal_ranks",
            "incomplete_pairs": "reject",
            "label_join": "after_all_blind_predictions",
        },
        "selection": selection_rule(METHODS),
        "inputs_sha256": {name: digest(root / name) for name in PROTECTED_FILES},
    }


def require_unopened_holdouts(root, split):
    """Check for earlier acquisition without reading any holdout files."""
    private = root / "data/private"
    paths = [
        private / "raw" / row["source_case"]
        for row in split["assignments"]
        if row["partition"] != "train"
    ]
    paths.extend(
        private / f"re2_{part}_{kind}.json"
        for part in ("validation", "test")
        for kind in ("ids", "set")
    )
    if any(path.exists() for path in paths):
        raise ValueError("Cannot create a first validation plan after RE2 holdout acquisition.")


def validation_plan(root, *, freeze=False):
    """Create the private plan once. Verification never regenerates either file."""
    path = root / PLAN_PATH
    create = freeze and not path.exists()
    if not create and not path.is_file():
        raise FileNotFoundError(
            "Missing RE2 validation plan. Run --freeze-plan before acquisition."
        )
    split = project_split(root)
    contract = protocol(root, split)
    public = root / PROTOCOL_PATH
    if public.read_bytes() != canonical_json(contract).encode():
        raise ValueError("Reviewed RE2 protocol, scoring code, settings or split changed.")
    if create:
        require_unopened_holdouts(root, split)
    registry_sha = digest(root / REGISTRY_PATH)
    training = prepare(root, verify_only=True)
    if (
        training["split_sha256"] != contract["split_sha256"]
        or digest(root / REGISTRY_PATH) != registry_sha
        or protocol(root, split) != contract
        or public.read_bytes() != canonical_json(contract).encode()
    ):
        raise ValueError("RE2 inputs changed while verifying the validation protocol.")
    assignments = [r for r in split["assignments"] if r["partition"] == "validation"]
    plan = {
        "schema_version": 1,
        "purpose": "re2_validation_only",
        "dataset_revision": contract["dataset_revision"],
        "split_sha256": contract["split_sha256"],
        "protocol_sha256": digest(public),
        "training_registry_sha256": registry_sha,
        "assignments": assignments,
    }
    if create:
        require_unopened_holdouts(root, split)
        publish_json(path, plan)
    if path.read_bytes() != canonical_json(plan).encode():
        raise ValueError("Frozen RE2 validation plan differs from verified inputs.")
    return plan


def evaluate_validation(plan, cases, rankings):
    """Apply the frozen rules to a complete batch after blind scoring."""
    check_predictions(rankings, cases, plan["assignments"], METHODS)
    results = evaluate(rankings, cases, methods=METHODS)
    return results, decide(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze-plan", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    plan = validation_plan(ROOT, freeze=args.freeze_plan)
    print(f"Verified RE2 validation plan for {len(plan['assignments'])} incidents.")
    print(f"Protocol SHA-256 {plan['protocol_sha256']}")
    print(f"Local plan SHA-256 {digest(ROOT / PLAN_PATH)}")
    print("No validation or test telemetry read. No ranking method selected.")


if __name__ == "__main__":
    main()
