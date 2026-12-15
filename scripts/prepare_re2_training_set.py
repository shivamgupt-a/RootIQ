"""Prepare metrics, logs and traces for the frozen RE2-OB training partition."""

import argparse
import json
import re
from pathlib import Path
from uuid import uuid4

import pandas as pd
from prepare_re2_development_set import (
    MODALITIES,
    development_cases,
    development_plan,
    prepare_incident,
)
from prepare_re2_development_set import REGISTRY_PATH as DEVELOPMENT_PATH
from prepare_training_set import digest, publish_json, read_json

from rootiq.evaluation.re2_splits import INDEX_PATH, SPLIT_PATH, project_split
from rootiq.evaluation.splits import require_training_cases

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = Path("data/private/re2_training_set.json")
IDS_PATH = Path("data/private/re2_training_ids.json")


def training_plan(root):
    split = project_split(root)
    plan = development_plan(root)
    development = read_json(root / DEVELOPMENT_PATH)
    inspected = development_cases(root, plan, development)
    names = [r["source_case"] for r in split["assignments"] if r["partition"] == "train"]
    require_training_cases(split, names)
    require_training_cases(split, [case["source_case"] for case in inspected])
    if (
        len(names) != 54
        or split["dataset_revision"] != plan["dataset_revision"]
        or any(not re.fullmatch(r"re2ob_[a-z0-9]+_[a-z]+_[1-3]", name) for name in names)
    ):
        raise ValueError("Expected all 54 training cases at the pinned RE2 revision.")
    return split, names, development


def training_ids(root, names, prior, *, create):
    path = root / IDS_PATH
    if create and not path.exists():
        ids = publish_json(path, {name: prior.get(name) or f"inc_{uuid4().hex}" for name in names})
    else:
        ids = read_json(path)
    if (
        set(ids) != set(names)
        or len(set(ids.values())) != len(names)
        or any(not re.fullmatch(r"inc_[a-f0-9]{32}", value) for value in ids.values())
        or any(ids.get(name) != identifier for name, identifier in prior.items())
    ):
        raise ValueError("Invalid RE2 training IDs or changed development mapping.")
    return ids


def incident_files(case):
    raw = Path("data/private/raw") / case["source_case"]
    blind = Path("data/blind") / case["incident_id"]
    return [
        *(base / f"{modality}.parquet" for base in (raw, blind) for modality in MODALITIES),
        blind / "incident.json",
    ]


def prepare(root, *, verify_only=False):
    """Always derive the complete cohort from the split before opening any telemetry."""
    split, names, development = training_plan(root)
    path = root / REGISTRY_PATH
    create = not verify_only and not path.exists()
    saved = None if create else read_json(path)
    prior = {c["source_case"]: c["incident_id"] for c in development["cases"]}
    catalogue = pd.read_parquet(root / INDEX_PATH).set_index("case").loc[names]
    if not (catalogue.has_logs & catalogue.has_traces).all() or not (
        catalogue[["n_timesteps", "n_logs", "n_traces"]].gt(0).all().all()
    ):
        raise ValueError("The RE2 training catalogue requires all three modalities.")
    if create:
        missing = [
            root / "data/private/raw" / name / f"{modality}.parquet"
            for name in names
            for modality in MODALITIES
            if not (root / "data/private/raw" / name / f"{modality}.parquet").is_file()
        ]
        if missing:
            raise FileNotFoundError(
                f"Missing {len(missing)} training files. Run download_training_set.ps1 "
                "-Partition Re2Training to resume."
            )
    ids = training_ids(root, names, prior, create=create)
    assignments = {r["source_case"]: r for r in split["assignments"]}
    cases = [
        {
            **assignments[name],
            "incident_id": ids[name],
            "inject_time": int(row.inject_time),
            "counts": {
                "metrics": int(row.n_timesteps),
                "logs": int(row.n_logs),
                "traces": int(row.n_traces),
            },
        }
        for name, row in catalogue.iterrows()
    ]
    header = {
        "schema_version": 1,
        "purpose": "re2_training_only",
        "dataset_revision": split["dataset_revision"],
        "split_sha256": digest(root / SPLIT_PATH),
        "development_registry_sha256": digest(root / DEVELOPMENT_PATH),
        "index_sha256": split["provenance"]["index_sha256"],
        "cases": cases,
    }
    if not create and (
        not isinstance(saved, dict) or any(saved.get(k) != v for k, v in header.items())
    ):
        raise ValueError("The registered RE2 training cases or their provenance changed.")

    hashes = {}
    for position, case in enumerate(cases, 1):
        name = case["source_case"]
        if create:
            # Never repair or replace a previously inspected incident.
            hashes.update(
                prepare_incident(root, case, catalogue.loc[name], create=name not in prior)
            )
        else:
            # Each blind export was checked against its projection before registration.
            # Byte-identical inputs and outputs allow subsequent checks without re-encoding.
            hashes.update({p.as_posix(): digest(root / p) for p in incident_files(case)})
        if position % 10 == 0:
            print(f"Checked {position}/{len(cases)} training incidents.", flush=True)
    if any(hashes.get(key) != value for key, value in development["file_sha256"].items()) or (
        set(development["file_sha256"])
        != {p.as_posix() for c in development["cases"] for p in incident_files(c)}
    ):
        raise ValueError("RE2 development inputs changed.")
    for modality in MODALITIES:
        unique = {hashes[f"data/private/raw/{name}/{modality}.parquet"] for name in names}
        if len(unique) != len(names):
            raise ValueError(f"Duplicate RE2 training sources for {modality}.")
    if digest(root / SPLIT_PATH) != header["split_sha256"] or (
        digest(root / DEVELOPMENT_PATH) != header["development_registry_sha256"]
    ):
        raise ValueError("RE2 metadata changed during preparation.")
    registry = {**header, "file_sha256": hashes}
    if (publish_json(path, registry) if create else saved) != registry:
        raise ValueError("RE2 training files differ from the registered hashes.")
    print(f"Verified {len(cases)} RE2 training incidents and {len(hashes)} files.")
    return registry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--download-plan", action="store_true")
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.download_plan:
        split, names, _ = training_plan(ROOT)
        print(json.dumps({"dataset_revision": split["dataset_revision"], "source_cases": names}))
    else:
        prepare(ROOT, verify_only=args.verify_only)


if __name__ == "__main__":
    main()
