"""Acquire only the metrics assigned by the previously frozen RE2 test plan."""

import argparse
import json
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path
from uuid import uuid4

import pandas as pd
from freeze_re2_test import PLAN_PATH, test_plan
from prepare_re2_development_set import project_telemetry, publish_parquet
from prepare_re2_training_set import REGISTRY_PATH as TRAINING
from prepare_re2_validation_set import REGISTRY_PATH as VALIDATION
from prepare_re2_validation_set import require_record
from prepare_training_set import digest, publish_json, read_json

from rootiq.evaluation.re2_splits import INDEX_PATH

ROOT = Path(__file__).resolve().parents[1]
IDS_PATH = Path("data/private/re2_test_ids.json")
REGISTRY_PATH = Path("data/private/re2_test_set.json")
PREDICTIONS_PATH = PLAN_PATH.with_name("re2_test_predictions_v1.json")
RESULTS_PATH = PLAN_PATH.with_name("re2_test_results_v1.json")


def assigned_names(plan):
    rows = plan["assignments"]
    names = [r["source_case"] for r in rows]
    if (
        plan["purpose"] != "re2_final_test_only"
        or plan["primary"] != "metrics"
        or not re.fullmatch(r"[a-f0-9]{40}", plan["dataset_revision"])
        or len(names) != 18
        or len(set(names)) != 18
        or any(r["partition"] != "test" for r in rows)
        or any(not re.fullmatch(r"re2ob_[a-z0-9]+_[a-z]+_[1-3]", n) for n in names)
    ):
        raise ValueError("Expected the 18 frozen RE2 metrics test assignments.")
    return names


def download_plan(root):
    with redirect_stdout(sys.stderr):
        plan = test_plan(root)
    return {"dataset_revision": plan["dataset_revision"], "source_cases": assigned_names(plan)}


def prepare(root, *, verify_only=False):
    plan = test_plan(root)
    names = assigned_names(plan)
    path = root / REGISTRY_PATH
    create = not verify_only and not path.exists()
    if create and any((root / p).exists() for p in (PREDICTIONS_PATH, RESULTS_PATH)):
        raise ValueError("Cannot recreate a missing RE2 test registry after scoring.")
    saved = None if create else read_json(path)
    catalogue = pd.read_parquet(root / INDEX_PATH).set_index("case").loc[names]
    prior = [read_json(root / p) for p in (TRAINING, VALIDATION)]
    seen = {value for part in prior for value in part["file_sha256"].values()}
    prior_ids = {case["incident_id"] for part in prior for case in part["cases"]}
    sources = {name: Path("data/private/raw") / name / "metrics.parquet" for name in names}
    hashes = {}
    for source in sources.values():
        value = digest(root / source)
        if value in seen:
            raise ValueError("Duplicate RE2 metrics across or within partitions.")
        seen.add(value)
        hashes[source.as_posix()] = value

    ids_path = root / IDS_PATH
    if create and not ids_path.exists():
        publish_json(ids_path, {name: f"inc_{uuid4().hex}" for name in names})
    ids = read_json(ids_path)
    if (
        set(ids) != set(names)
        or any(not re.fullmatch(r"inc_[0-9a-f]{32}", value) for value in ids.values())
        or len(set(ids.values())) != len(names)
        or prior_ids.intersection(ids.values())
    ):
        raise ValueError("Invalid or reused RE2 test incident IDs.")
    cases = [
        {
            **row,
            "incident_id": ids[row["source_case"]],
            "inject_time": int(catalogue.at[row["source_case"], "inject_time"]),
        }
        for row in plan["assignments"]
    ]
    header = {
        "schema_version": 1,
        "purpose": plan["purpose"],
        "plan_sha256": digest(root / PLAN_PATH),
        "ids_sha256": digest(ids_path),
        "cases": cases,
    }
    if not create and any(saved.get(k) != v for k, v in header.items()):
        raise ValueError("The registered RE2 test roster or provenance changed.")

    for case in cases:
        name = case["source_case"]
        source = sources[name]
        blind = Path("data/blind") / ids[name]
        manifest, exported = blind / "incident.json", blind / "metrics.parquet"
        frame = project_telemetry(root / source, "metrics", catalogue.loc[name])
        if create:
            (root / blind).mkdir(parents=True, exist_ok=True)
            if not (root / exported).exists():
                publish_parquet(root / exported, frame)
        require_record(
            root / manifest,
            {
                "incident_id": ids[name],
                "application": "Online Boutique",
                "schema_version": 1,
                "modalities": ["metrics"],
            },
            create=create,
        )
        if not pd.read_parquet(root / exported).equals(frame):
            raise ValueError("Blind test metrics differ from their source projection.")
        if digest(root / source) != hashes[source.as_posix()]:
            raise ValueError("RE2 test source changed during preparation.")
        for file in (manifest, exported):
            hashes[file.as_posix()] = digest(root / file)

    require_record(root / PLAN_PATH, plan, create=False)
    require_record(ids_path, ids, create=False)
    registry = {**header, "file_sha256": hashes}
    require_record(path, registry, create=create)
    print(f"Verified {len(cases)} RE2 test incidents and {len(hashes)} files.")
    return plan, registry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--download-plan", action="store_true")
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.download_plan:
        print(json.dumps(download_plan(ROOT)))
    else:
        prepare(ROOT, verify_only=args.verify_only)


if __name__ == "__main__":
    main()
