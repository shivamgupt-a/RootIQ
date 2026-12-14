"""Prepare the 25 validation cases under a frozen selection plan."""

import argparse
import json
import re
from pathlib import Path
from uuid import uuid4

import pandas as pd
from prepare_training_set import digest, publish_json, read_json, verify_frame

from rootiq.data import load_metrics
from rootiq.evaluation.splits import verified_project_split

ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = Path("data/private/splits/validation_plan_v1.json")
REGISTRY_PATH = Path("data/private/validation_set.json")
CONFIGS = (
    "configs/validation_selection.json",
    "configs/statistical_baseline.json",
    "configs/isolation_forest.json",
)


def holdout_assignments(split, partition):
    if partition not in {"validation", "test"}:
        raise ValueError("Expected a holdout partition.")
    cases = [row for row in split["assignments"] if row["partition"] == partition]
    names = [row["source_case"] for row in cases]
    if len(set(names)) != len(names) or len(names) != 25:
        raise ValueError(f"Expected 25 unique {partition} assignments.")
    if any(not re.fullmatch(r"re1ob_[a-z0-9]+_[a-z]+_[1-5]", name) for name in names):
        raise ValueError(f"Invalid {partition} source case path.")
    return cases


def validation_plan(root, *, freeze=False):
    split = verified_project_split(root)
    if not re.fullmatch(r"[a-f0-9]{40}", split["dataset_revision"]):
        raise ValueError("Expected a pinned dataset revision.")
    cases = holdout_assignments(split, "validation")
    plan = {
        "dataset_revision": split["dataset_revision"],
        "split_sha256": digest(root / "data/private/splits/re1_ob_v1.json"),
        "configs_sha256": {path: digest(root / path) for path in CONFIGS},
        "selection": read_json(root / CONFIGS[0]),
        "window_protocol": read_json(root / CONFIGS[1]),
        "forest": read_json(root / CONFIGS[2]),
        "selection_rule": "budget_then_top1_then_mrr_v1",
        "selection_code_sha256": digest(root / "src/rootiq/evaluation/selection.py"),
    }
    path = root / PLAN_PATH
    if freeze and not path.exists():
        publish_json(path, plan)
    if read_json(path) != plan:
        raise ValueError("The validation plan is frozen. Its configuration or split has changed.")
    return plan, cases


def prepare(root, plan, assignments, *, verify_only=False):
    return prepare_holdout(
        root, plan, assignments, "validation", PLAN_PATH, verify_only=verify_only
    )


def prepare_holdout(root, plan, assignments, partition, plan_path, *, verify_only=False):
    names = {case["source_case"] for case in assignments}
    split = verified_project_split(root)
    if (
        assignments != holdout_assignments(split, partition)
        or plan != read_json(root / plan_path)
        or plan["dataset_revision"] != split["dataset_revision"]
        or plan["split_sha256"] != digest(root / "data/private/splits/re1_ob_v1.json")
    ):
        raise ValueError(f"Preparation requires the frozen plan and exact {partition} assignments.")
    path = root / f"data/private/{partition}_set.json"
    ids_path = root / f"data/private/{partition}_ids.json"
    old = read_json(path) if path.exists() or verify_only else None
    ids = (
        read_json(ids_path)
        if ids_path.exists() or old is not None
        else publish_json(ids_path, {name: f"inc_{uuid4().hex}" for name in sorted(names)})
    )
    prior = ["training"] if partition == "validation" else ["training", "validation"]
    prior_ids, prior_hashes = set(), set()
    for earlier in prior:
        registry = read_json(root / f"data/private/{earlier}_set.json")
        prior_ids.update(case["incident_id"] for case in registry["cases"])
        prior_hashes.update(
            value for key, value in registry["file_sha256"].items() if "/raw/" in key
        )
    if (
        set(ids) != names
        or len(set(ids.values())) != len(names)
        or prior_ids.intersection(ids.values())
        or any(not re.fullmatch(r"inc_[a-f0-9]{32}", value) for value in ids.values())
    ):
        raise ValueError(f"Invalid {partition} incident IDs.")
    plan_sha256 = digest(root / plan_path)
    if old is not None and (
        old["plan_sha256"] != plan_sha256
        or old["purpose"] != f"{partition}_only"
        or {case["source_case"]: case["incident_id"] for case in old["cases"]} != ids
    ):
        raise ValueError(
            f"{partition.capitalize()} registry disagrees with the plan or incident IDs."
        )

    catalogue = pd.read_parquet(root / "data/private/raw/cases.parquet").set_index("case")
    cases, hashes = [], {}
    for assignment in assignments:
        name = assignment["source_case"]
        row = catalogue.loc[name]
        identifier = ids[name]
        raw = root / "data/private/raw" / name / "metrics.parquet"
        blind = root / "data/blind" / identifier
        metrics, manifest = blind / "metrics.parquet", blind / "incident.json"
        metadata = {
            "incident_id": identifier,
            "application": "Online Boutique",
            "schema_version": 1,
            "modalities": ["metrics"],
        }
        frame = load_metrics(raw)
        verify_frame(frame, row)
        if old is None:
            blind.mkdir(parents=True, exist_ok=True)
            if not metrics.exists():
                # Re-export columns without upstream metadata, preserving source timestamps.
                temporary = blind / f"{uuid4().hex}.part"
                export = pd.read_parquet(raw)
                export.attrs = {}
                try:
                    export.to_parquet(temporary, index=False)
                    try:
                        temporary.rename(metrics)
                    except FileExistsError:
                        pass
                finally:
                    temporary.unlink(missing_ok=True)
            if not manifest.exists():
                publish_json(manifest, metadata)
        if read_json(manifest) != metadata:
            raise ValueError(f"Unexpected metadata on blind {partition} incident.")
        pd.testing.assert_frame_equal(frame, load_metrics(metrics))
        hashes.update(
            {
                file.relative_to(root).as_posix(): digest(file)
                for file in (
                    raw,
                    metrics,
                    manifest,
                )
            }
        )
        cases.append({**assignment, "incident_id": identifier, "inject_time": int(row.inject_time)})

    raw_hashes = [value for key, value in hashes.items() if "/raw/" in key]
    if len(set(raw_hashes)) != len(names) or prior_hashes.intersection(raw_hashes):
        raise ValueError(f"Duplicate source measurements found in {partition} preparation.")
    registry = {
        "purpose": f"{partition}_only",
        "dataset_revision": plan["dataset_revision"],
        "split_sha256": plan["split_sha256"],
        "plan_sha256": plan_sha256,
        "cases": cases,
        "file_sha256": hashes,
    }
    if (old if old is not None else publish_json(path, registry)) != registry:
        raise ValueError(f"Prepared {partition} files differ from the verified registry.")
    print(f"Verified {len(cases)} {partition} incidents and {len(hashes)} file hashes.", flush=True)
    return registry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--freeze-plan", action="store_true")
    mode.add_argument("--download-plan", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    plan, cases = validation_plan(ROOT, freeze=args.freeze_plan)
    if args.freeze_plan:
        print(f"Frozen validation plan at {ROOT / PLAN_PATH}")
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
        prepare(ROOT, plan, cases, verify_only=args.verify_only)


if __name__ == "__main__":
    main()
