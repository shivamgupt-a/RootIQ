"""Freeze, prepare and verify the RE2-OB development cohort."""

import argparse
import json
import os
import re
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pyarrow.parquet as pq
from prepare_training_set import digest, publish_json, read_json, verify_frame

from rootiq.data import load_metrics
from rootiq.data.logs import LOG_COLUMNS, normalize_logs
from rootiq.data.traces import TRACE_COLUMNS, normalize_spans
from rootiq.evaluation.re2_splits import PLAN_PATH, SPLIT_PATH, project_split
from rootiq.evaluation.splits import require_training_cases

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = Path("data/private/re2_development_set.json")
MODALITIES = ("metrics", "logs", "traces")


def development_plan(root, *, freeze=False):
    initial = read_json(root / "data/private/initial_incident.json")
    revision = initial["dataset_revision"]
    catalogue = "data/private/raw/cases.parquet"
    index_hash = digest(root / catalogue)
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or (
        initial["file_sha256"][catalogue] != index_hash
    ):
        raise ValueError("Expected the pinned RCAEval revision and catalogue.")
    config_path = root / "configs/re2_development.json"
    settings = read_json(config_path)
    if settings["dataset"] != "RE2-OB":
        raise ValueError("The development cohort requires RE2 Online Boutique.")
    index = pd.read_parquet(root / catalogue)
    rows = index.loc[index.dataset.eq("RE2-OB") & index.repetition.eq(settings["repetition"])]
    cases = []
    for selection in settings["scenarios"]:
        matches = rows.loc[
            rows.root_cause_service.eq(selection["service"]) & rows.fault.eq(selection["fault"])
        ]
        if len(matches) != 1:
            raise ValueError("Each scenario must identify exactly one RE2-OB incident.")
        row = next(matches.itertuples(index=False))
        if (
            not row.has_logs
            or not row.has_traces
            or not re.fullmatch(r"re2ob_[a-z0-9]+_[a-z]+_[1-3]", row.case)
        ):
            raise ValueError("Expected a case with localisable names and all three modalities.")
        cases.append(
            {
                "source_case": row.case,
                "root_cause_service": row.root_cause_service,
                "fault": row.fault,
                "inject_time": int(row.inject_time),
                "scenario_group": f"RE2-OB|{row.root_cause_service}|{row.fault}",
                "counts": {
                    "metrics": int(row.n_timesteps),
                    "logs": int(row.n_logs),
                    "traces": int(row.n_traces),
                },
            }
        )
    if not cases or len({case["scenario_group"] for case in cases}) != len(cases):
        raise ValueError("Development scenarios must be unique and nonempty.")
    plan = {
        "purpose": "re2_development_only",
        "dataset_revision": revision,
        "index_sha256": index_hash,
        "config_sha256": digest(config_path),
        "cases": cases,
    }
    path = root / PLAN_PATH
    if freeze and not path.exists():
        if any(
            (root / "data/private/raw" / case["source_case"] / f"{name}.parquet").exists()
            for case in cases
            for name in MODALITIES
        ):
            raise ValueError("Freeze the RE2 development plan before acquiring telemetry.")
        publish_json(path, plan)
    if read_json(path) != plan:
        raise ValueError("RE2 development plan disagrees with the pinned inputs.")
    split = root / SPLIT_PATH
    if split.exists() or split.with_suffix(".json.sha256").exists():
        require_training_cases(project_split(root), [case["source_case"] for case in cases])
    return plan


def publish_parquet(path, frame):
    """Publish a complete blind export once. The caller checks any existing copy."""
    staging = path.with_name(f"{uuid4().hex}.part")
    try:
        frame.to_parquet(staging, index=False)
        try:
            os.link(staging, path)
        except FileExistsError:
            pass
    finally:
        staging.unlink(missing_ok=True)


def project_telemetry(raw, modality, row):
    """Check the time axis against the selected case before dropping source metadata."""
    if modality == "metrics":
        verify_frame(load_metrics(raw), row)
        frame = pd.read_parquet(raw)
        frame.attrs = {}
        return frame
    if modality == "logs":
        frame = normalize_logs(pd.read_parquet(raw, columns=LOG_COLUMNS))
        times = frame.time
    else:
        frame = normalize_spans(pd.read_parquet(raw, columns=TRACE_COLUMNS))
        times = frame.start
    first = pd.Timestamp(row.time_start, unit="s", tz="UTC")
    stop = pd.Timestamp(row.time_end + 1, unit="s", tz="UTC")
    if not times.between(first, stop, inclusive="left").all():
        raise ValueError(f"{modality} timestamps fall outside the incident.")
    return frame


def prepare_incident(root, case, row, *, create):
    """Project one RE2 incident and check all three exports against the source."""
    source = root / "data/private/raw" / case["source_case"]
    blind = root / "data/blind" / case["incident_id"]
    manifest = blind / "incident.json"
    metadata = {
        "incident_id": case["incident_id"],
        "application": "Online Boutique",
        "schema_version": 1,
        "modalities": list(MODALITIES),
    }
    if create:
        blind.mkdir(parents=True, exist_ok=True)
        publish_json(manifest, metadata)
    if read_json(manifest) != metadata:
        raise ValueError("Blind metadata disagrees with the RE2 schema or ID.")
    hashes = {manifest.relative_to(root).as_posix(): digest(manifest)}
    for modality in MODALITIES:
        raw, exported = source / f"{modality}.parquet", blind / f"{modality}.parquet"
        if pq.ParquetFile(raw).metadata.num_rows != case["counts"][modality]:
            raise ValueError(f"{modality} row count disagrees with the pinned catalogue.")
        frame = project_telemetry(raw, modality, row)
        if create and not exported.exists():
            publish_parquet(exported, frame)
        if not pd.read_parquet(exported).equals(frame):
            raise ValueError(f"Blind {modality} differ from the projected source.")
        for file in (raw, exported):
            hashes[file.relative_to(root).as_posix()] = digest(file)
    return hashes


def development_cases(root, plan, saved, *, create=False):
    """Check the registry against the plan and opaque IDs without reading telemetry."""
    if not create and not isinstance(saved, dict):
        raise ValueError("Expected the existing RE2 development registry.")
    ids_path = root / "data/private/re2_development_ids.json"
    sources = [case["source_case"] for case in plan["cases"]]
    ids = (
        read_json(ids_path)
        if ids_path.exists() or saved is not None
        else publish_json(ids_path, {name: f"inc_{uuid4().hex}" for name in sources})
    )
    if (
        set(ids) != set(sources)
        or len(set(ids.values())) != len(sources)
        or any(not re.fullmatch(r"inc_[a-f0-9]{32}", identifier) for identifier in ids.values())
    ):
        raise ValueError("Expected one opaque incident ID per RE2 development case.")
    cases = [{**case, "incident_id": ids[case["source_case"]]} for case in plan["cases"]]
    plan_hash = digest(root / PLAN_PATH)
    if saved is not None and (
        saved["plan_sha256"] != plan_hash
        or saved["cases"] != cases
        or saved["purpose"] != plan["purpose"]
        or saved["dataset_revision"] != plan["dataset_revision"]
    ):
        raise ValueError("The local registry disagrees with the RE2 development plan.")
    return cases


def prepare(root, plan, *, verify_only=False):
    if plan != development_plan(root):
        raise ValueError("Preparation requires the frozen RE2 cohort.")
    path = root / REGISTRY_PATH
    create = not verify_only and not path.exists()
    saved = None if create else read_json(path)
    cases = development_cases(root, plan, saved, create=create)
    plan_hash = digest(root / PLAN_PATH)
    catalogue = pd.read_parquet(root / "data/private/raw/cases.parquet").set_index("case")
    hashes = {}
    for case in cases:
        row = catalogue.loc[case["source_case"]]
        hashes.update(prepare_incident(root, case, row, create=create))
    registry = {
        "purpose": plan["purpose"],
        "dataset_revision": plan["dataset_revision"],
        "plan_sha256": plan_hash,
        "cases": cases,
        "file_sha256": hashes,
    }
    if (saved if saved is not None else publish_json(path, registry)) != registry:
        raise ValueError("RE2 development files differ from the registered hashes.")
    print(f"Verified {len(cases)} RE2 development incidents and {len(hashes)} files.")
    return registry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze-plan", action="store_true")
    mode.add_argument("--download-plan", action="store_true")
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    plan = development_plan(ROOT, freeze=args.freeze_plan)
    if args.download_plan:
        print(
            json.dumps(
                {
                    "dataset_revision": plan["dataset_revision"],
                    "source_cases": [case["source_case"] for case in plan["cases"]],
                }
            )
        )
    elif args.freeze_plan:
        print(f"Froze {len(plan['cases'])} RE2 development scenarios.")
    else:
        prepare(ROOT, plan, verify_only=args.verify_only)


if __name__ == "__main__":
    main()
