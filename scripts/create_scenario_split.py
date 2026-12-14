"""Freeze a metadata-only RE1-OB split without opening held-out telemetry."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from rootiq.evaluation.development import check_development_metadata
from rootiq.evaluation.splits import (
    build_scenario_assignment,
    canonical_json,
    freeze_split,
    load_frozen_split,
    require_training_cases,
    scenario_key,
)

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "data/private"
SPLIT_PATH = PRIVATE / "splits/re1_ob_v1.json"


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    config_path = ROOT / "configs/scenario_split.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if config["dataset"] != "RE1-OB" or config["algorithm"] != "balanced_scenario_matching_v1":
        raise ValueError("Unsupported scenario-splitting protocol.")
    if config["group_counts"] != {"train": 15, "validation": 5, "test": 5}:
        raise ValueError("This version requires the declared balanced 15/5/5 group split.")
    if config["schema_version"] != 1 or config["group_columns"] != [
        "dataset",
        "root_cause_service",
        "fault",
    ]:
        raise ValueError("Unsupported grouping contract.")
    selection_path = PRIVATE / "development_selection.json"
    selection = json.loads(selection_path.read_text(encoding="utf-8"))
    initial = json.loads((PRIVATE / "initial_incident.json").read_text(encoding="utf-8"))
    registry = json.loads((PRIVATE / "development_set.json").read_text(encoding="utf-8"))
    index_path = PRIVATE / "raw/cases.parquet"
    index_digest = checksum(index_path)
    if index_digest != initial["file_sha256"]["data/private/raw/cases.parquet"]:
        raise ValueError("The pinned case catalogue has changed.")
    if selection["index_sha256"] != index_digest:
        raise ValueError("Exposure catalogue and split catalogue disagree.")
    if registry["selection_sha256"] != checksum(selection_path):
        raise ValueError("Development exposure records changed after preparation.")
    if (
        len(
            {
                selection["dataset_revision"],
                initial["dataset_revision"],
                registry["dataset_revision"],
            }
        )
        != 1
    ):
        raise ValueError("Dataset revisions disagree.")
    forced = {
        scenario_key(row["dataset"], row["root_cause_service"], row["fault"])
        for row in selection["cases"]
    }
    if forced != set(selection["exclude_scenario_groups_from_future_test"]):
        raise ValueError("Inspected-group exclusion list disagrees with exposed cases.")

    # Only this small catalogue is read. No per-incident metrics/logs/traces are opened.
    index = pd.read_parquet(index_path)
    assignment = build_scenario_assignment(index, forced, seed=config["seed"])
    manifest = {
        "schema_version": 1,
        "protocol": config,
        "dataset_revision": selection["dataset_revision"],
        "provenance": {
            "index_sha256": index_digest,
            "exposure_sha256": checksum(selection_path),
            "configuration_sha256": checksum(config_path),
        },
        "forced_train_groups": sorted(forced),
        "assignments": json.loads(assignment.to_json(orient="records")),
    }
    require_training_cases(manifest, [case["source_case"] for case in registry["cases"]])
    check_development_metadata(ROOT, registry)
    check_development_metadata(ROOT, initial)
    if args.verify_only:
        if load_frozen_split(SPLIT_PATH) != manifest:
            raise ValueError("Current inputs disagree with the frozen split.")
    else:
        freeze_split(SPLIT_PATH, manifest)

    available = {case["source_case"] for case in registry["cases"]}
    training_path = PRIVATE / "training_set.json"
    if training_path.exists():
        training = json.loads(training_path.read_text(encoding="utf-8"))
        registered = [case["source_case"] for case in training["cases"]]
        require_training_cases(manifest, registered)
        if (
            training["purpose"] != "training_only"
            or training["split_sha256"] != checksum(SPLIT_PATH)
            or training["dataset_revision"] != manifest["dataset_revision"]
            or len(registered) != int(assignment.partition.eq("train").sum())
        ):
            raise ValueError("Training registry disagrees with the frozen assignment.")
        available.update(registered)
    for partition in ("validation", "test"):
        registry_path = PRIVATE / f"{partition}_set.json"
        if not registry_path.exists():
            continue
        holdout = json.loads(registry_path.read_text(encoding="utf-8"))
        registered = [case["source_case"] for case in holdout["cases"]]
        expected = set(assignment.loc[assignment.partition.eq(partition), "source_case"])
        if (
            holdout["purpose"] != f"{partition}_only"
            or holdout["split_sha256"] != checksum(SPLIT_PATH)
            or holdout["dataset_revision"] != manifest["dataset_revision"]
            or len(registered) != len(expected)
            or set(registered) != expected
        ):
            raise ValueError(f"{partition.capitalize()} registry disagrees with the frozen split.")
        available.update(registered)
    counts = []
    for partition in ("train", "validation", "test"):
        selected = assignment.loc[assignment.partition.eq(partition)]
        existing = 0
        for name in selected.source_case:
            location = (PRIVATE / "raw" / name / "metrics.parquet").resolve()
            if not location.is_relative_to(ROOT):
                raise ValueError("A catalogue path escapes RootIQ.")
            existing += location.is_file()
        counts.append(
            {
                "partition": partition,
                "scenario_groups": selected.scenario_group.nunique(),
                "catalogue_incidents": len(selected),
                "registered_blind_incidents": int(selected.source_case.isin(available).sum()),
                "local_raw_metrics_files": existing,
                "service_categories": selected.root_cause_service.nunique(),
                "fault_categories": selected.fault.nunique(),
            }
        )
    summary = {
        "dataset": "RE1-OB",
        "scope": "metadata-only split; no models fitted or tuned",
        "seed": config["seed"],
        "partitions": counts,
        "reserved_inspected_scenario_groups": len(forced),
        "split_sha256": checksum(SPLIT_PATH),
        "dataset_revision": selection["dataset_revision"],
        "group_definition": config["group_columns"],
        "case_index_other_datasets_excluded": len(index) - len(assignment),
        "holdout": "Unseen service/fault combinations within the same application "
        "and known categories",
        "safeguards": [
            "Every scenario's five repetitions and all derived windows share one partition.",
            "All six inspected scenarios and their repetitions are training-only.",
            "Assignments depend on metadata coverage and seed, never measured performance.",
            "Each partition covers every service and fault category.",
            "Existing manifests are checksum-verified; "
            "changed inputs or seeds cannot overwrite them.",
            "The development baseline runner rejects validation, test, and unknown source cases.",
            "Test telemetry must remain unopened until the evaluation protocol is frozen.",
        ],
    }
    if not args.verify_only:
        output = ROOT / "reports/generated/scenario_split"
        output.mkdir(parents=True, exist_ok=True)
        (output / "summary.json").write_text(canonical_json(summary), encoding="utf-8")
        pd.DataFrame(counts).to_csv(output / "partition_counts.csv", index=False)
        distribution = (
            assignment.groupby(["partition", "fault"], observed=True).size().unstack(fill_value=0)
        )
        distribution.to_csv(output / "fault_category_counts.csv")
        services = (
            assignment.groupby(["partition", "root_cause_service"], observed=True)
            .size()
            .unstack(fill_value=0)
        )
        services.to_csv(output / "service_category_counts.csv")
        table = pd.DataFrame(counts).to_html(index=False, border=0)
        page = (
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            "<title>RootIQ scenario split</title><style>body{font:16px/1.65 system-ui;"
            "max-width:1200px;padding:25px;margin:auto;color:#20394b}table{border-collapse:collapse;"
            "font-size:14px}td,th{padding:10px;border-bottom:1px solid #ddd;text-align:left}"
            "th{background:#edf5f7}.scroll{overflow:auto}code{background:#edf5f7;padding:3px}</style>"
            "<h1>Frozen RE1 Online Boutique scenario split</h1>"
            "<p>125 catalogue incidents, 25 service/fault scenarios, "
            "five repetitions per scenario. "
            "The six inspected scenarios are reserved for training.</p>"
            '<div class="scroll">' + table + "</div>"
            f"<p>The private registries list {len(available)} blind incidents. "
            "The raw column counts local measurement files. Experiment reports track "
            "which incidents each method scored.</p>"
            "<h2>What this tests</h2><p>Validation and test hold out service/fault combinations "
            "while all partitions retain all five service and fault categories. This does not "
            "establish unseen-service, unseen-fault-type, or cross-application generalization.</p>"
            "<h2>Protection</h2><p>Private assignments and checksum: "
            "<code>data/private/splits/re1_ob_v1.json</code>. "
            "Public summaries contain counts only. "
            "The development runner checks case membership before opening telemetry. "
            "The split audit uses catalogue and registry metadata only.</p>"
            "<h2>Evaluation plan</h2><p>Compare methods on training incidents, select "
            "thresholds on validation, then perform the locked test once. Each held-out "
            "partition has five scenario groups with five repetitions each.</p>"
            '<p><a href="partition_counts.csv">Partition counts</a> · '
            '<a href="summary.json">Split audit summary</a></p></html>'
        )
        (output / "index.html").write_text(page, encoding="utf-8")
    print(pd.DataFrame(counts).to_string(index=False))
    print(f"Frozen manifest verified: {SPLIT_PATH}")
    print("This audit reads catalogue and registry metadata only.")


if __name__ == "__main__":
    main()
