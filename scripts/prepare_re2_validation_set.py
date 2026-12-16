"""Acquire only the 18 assignments in the verified RE2 validation plan."""

import argparse
import json
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pyarrow.parquet as pq
from freeze_re2_validation import PLAN_PATH, validation_plan
from prepare_re2_development_set import MODALITIES, project_telemetry, publish_parquet
from prepare_re2_training_set import REGISTRY_PATH as TRAINING_REGISTRY
from prepare_re2_training_set import incident_files
from prepare_training_set import digest, publish_json, read_json

from rootiq.data.traces import TRACE_COLUMNS, normalize_spans
from rootiq.evaluation.re2_splits import INDEX_PATH
from rootiq.evaluation.re2_training import TRAINING_MINUTES
from rootiq.evaluation.splits import canonical_json

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = Path("data/private/re2_validation_set.json")
IDS_PATH = Path("data/private/re2_validation_ids.json")
PREDICTIONS_PATH = PLAN_PATH.with_name("re2_validation_predictions_v1.json")
SELECTION_PATH = PLAN_PATH.with_name("selected_re2_method_v1.json")
# One pinned trace stream continues after the last metric second. See docs/re2_validation.md.
TRACE_TAIL_SHA256 = "e126fdd6b5d0bb5d8cb83aa0658234bdf047eabcc3c045ff0fc99078f2b1f408"
TRACE_TAIL_ROWS = 42510


def validation_names(plan):
    rows = plan["assignments"]
    names = [row["source_case"] for row in rows]
    if (
        len(names) != 18
        or len(set(names)) != 18
        or any(row["partition"] != "validation" for row in rows)
        or any(not re.fullmatch(r"re2ob_[a-z0-9]+_[a-z]+_[1-3]", name) for name in names)
    ):
        raise ValueError("Expected exactly 18 unique RE2 validation cases.")
    return names


def download_plan(root):
    # PowerShell consumes stdout as a single JSON document.
    with redirect_stdout(sys.stderr):
        plan = validation_plan(root)
    return {"dataset_revision": plan["dataset_revision"], "source_cases": validation_names(plan)}


def require_record(path, value, *, create):
    """Never replace a previous registration, prediction batch or selection."""
    if create and not path.exists():
        publish_json(path, value)
    if path.read_bytes() != canonical_json(value).encode():
        raise ValueError(f"{path.name} differs from the verified inputs.")


def project_trace_tail(source, row):
    """Preserve the full pinned stream only if every late start is outside scoring."""
    spans = normalize_spans(pd.read_parquet(source, columns=TRACE_COLUMNS))
    first = pd.Timestamp(row.time_start, unit="s", tz="UTC")
    stop = pd.Timestamp(row.time_end + 1, unit="s", tz="UTC")
    onset = pd.Timestamp(row.inject_time, unit="s", tz="UTC")
    late = spans.start.ge(stop)
    if (
        spans.start.lt(first).any()
        or late.sum() != TRACE_TAIL_ROWS
        or stop < onset + pd.Timedelta(minutes=TRAINING_MINUTES)
    ):
        raise ValueError("Unexpected RE2 trace coverage or overlap with scoring windows.")
    return spans


def export_validation(root, case, row, raw):
    """Use the training projections and schema, with a single audited trace exception."""
    blind = root / "data/blind" / case["incident_id"]
    blind.mkdir(parents=True, exist_ok=True)
    manifest = blind / "incident.json"
    metadata = {
        "incident_id": case["incident_id"],
        "application": "Online Boutique",
        "schema_version": 1,
        "modalities": list(MODALITIES),
    }
    require_record(manifest, metadata, create=True)
    hashes = {manifest.relative_to(root).as_posix(): digest(manifest)}
    for modality in MODALITIES:
        key = f"data/private/raw/{case['source_case']}/{modality}.parquet"
        source = root / key
        if pq.ParquetFile(source).metadata.num_rows != case["counts"][modality]:
            raise ValueError(f"{modality} row count disagrees with the pinned catalogue.")
        if modality == "traces" and raw[key] == TRACE_TAIL_SHA256:
            frame = project_trace_tail(source, row)
        else:
            frame = project_telemetry(source, modality, row)
        exported = blind / source.name
        if not exported.exists():
            publish_parquet(exported, frame)
        if not pd.read_parquet(exported).equals(frame):
            raise ValueError(f"Blind {modality} differ from the projected source.")
        hashes[key] = digest(source)
        hashes[exported.relative_to(root).as_posix()] = digest(exported)
    return hashes


def prepare(root, *, verify_only=False):
    plan = validation_plan(root)
    names = validation_names(plan)
    training = read_json(root / TRAINING_REGISTRY)
    path = root / REGISTRY_PATH
    create = not verify_only and not path.exists()
    if create and any((root / p).exists() for p in (PREDICTIONS_PATH, SELECTION_PATH)):
        raise ValueError("Cannot recreate a missing validation registry after scoring.")
    catalogue = pd.read_parquet(root / INDEX_PATH).set_index("case").loc[names]
    if not (catalogue.has_logs & catalogue.has_traces).all() or not (
        catalogue[["n_timesteps", "n_logs", "n_traces"]].gt(0).all().all()
    ):
        raise ValueError("Validation requires all three modalities.")

    # Reject reused recordings before creating any blind exports.
    raw = {}
    seen = set(training["file_sha256"].values())
    for name in names:
        for modality in MODALITIES:
            key = f"data/private/raw/{name}/{modality}.parquet"
            raw[key] = digest(root / key)
            if raw[key] in seen:
                raise ValueError(f"Duplicate validation or training source for {modality}.")
            seen.add(raw[key])

    ids_path = root / IDS_PATH
    if create and not ids_path.exists():
        publish_json(ids_path, {name: f"inc_{uuid4().hex}" for name in names})
    ids = read_json(ids_path)
    if (
        set(ids) != set(names)
        or any(not re.fullmatch(r"inc_[a-f0-9]{32}", value) for value in ids.values())
        or len(set(ids.values())) != len(names)
        or set(ids.values()).intersection(c["incident_id"] for c in training["cases"])
    ):
        raise ValueError("Invalid or reused RE2 validation IDs.")
    cases = []
    for assignment in plan["assignments"]:
        name = assignment["source_case"]
        row = catalogue.loc[name]
        cases.append(
            {
                **assignment,
                "incident_id": ids[name],
                "inject_time": int(row.inject_time),
                "counts": {
                    "metrics": int(row.n_timesteps),
                    "logs": int(row.n_logs),
                    "traces": int(row.n_traces),
                },
            }
        )
    header = {
        "schema_version": 1,
        "purpose": "re2_validation_only",
        "plan_sha256": digest(root / PLAN_PATH),
        "ids_sha256": digest(ids_path),
        "trace_starts_after_metrics": TRACE_TAIL_ROWS if TRACE_TAIL_SHA256 in raw.values() else 0,
        "cases": cases,
    }
    if not create:
        saved = read_json(path)
        if any(saved.get(k) != v for k, v in header.items()):
            raise ValueError("Validation roster or provenance changed.")
    hashes = dict(raw)
    for case in cases:
        if create:
            row = catalogue.loc[case["source_case"]]
            hashes.update(export_validation(root, case, row, raw))
        else:
            for file in incident_files(case):
                if file.as_posix() not in raw:
                    hashes[file.as_posix()] = digest(root / file)
    if any(hashes[k] != v for k, v in raw.items()) or (
        digest(root / TRAINING_REGISTRY) != plan["training_registry_sha256"]
    ):
        raise ValueError("RE2 inputs changed during preparation.")
    require_record(root / PLAN_PATH, plan, create=False)
    registry = {**header, "file_sha256": hashes}
    require_record(path, registry, create=create)
    print(f"Verified {len(cases)} RE2 validation incidents and {len(hashes)} files.")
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
