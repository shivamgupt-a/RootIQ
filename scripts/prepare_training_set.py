"""Prepare all and only frozen RE1-OB training incidents from pinned raw metrics."""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4

import pandas as pd

from rootiq.data import load_metrics
from rootiq.evaluation.development import check_development_metadata
from rootiq.evaluation.splits import canonical_json, require_training_cases, verified_project_split

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def publish_json(path, value):
    """Publish a complete new registry atomically, or read the existing winner."""
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        pending = Path(temp.name)
        temp.write(canonical_json(value).encode())
    try:
        try:
            os.link(pending, path)
        except FileExistsError:
            pass
        return read_json(path)
    finally:
        pending.unlink()


def training_plan(root):
    split = verified_project_split(root)
    names = [r["source_case"] for r in split["assignments"] if r["partition"] == "train"]
    require_training_cases(split, names)
    if not re.fullmatch(r"[a-f0-9]{40}", split["dataset_revision"]) or any(
        not re.fullmatch(r"re1ob_[a-z0-9]+_[a-z]+_[1-5]", name) for name in names
    ):
        raise ValueError("Invalid pinned revision or source case path.")
    return split, names


def verify_frame(frame, row):
    if (
        frame.shape != (row.n_timesteps, row.n_metrics)
        or frame.index[0].timestamp() != row.time_start
        or frame.index[-1].timestamp() != row.time_end
        or (frame.index < pd.Timestamp(row.inject_time, unit="s", tz="UTC")).sum()
        != row.normal_timesteps
    ):
        raise ValueError(f"Telemetry disagrees with the pinned catalogue for {row.name}.")


def prepare(root, split, names, *, verify_only=False):
    require_training_cases(split, names)
    if set(names) != {r["source_case"] for r in split["assignments"] if r["partition"] == "train"}:
        raise ValueError("The complete assigned training cohort is required.")
    private = root / "data/private"
    blind = root / "data/blind"
    catalogue = pd.read_parquet(private / "raw/cases.parquet").set_index("case")
    dev = read_json(private / "development_set.json")
    prior = {r["source_case"]: r["incident_id"] for r in dev["cases"]}
    require_training_cases(split, list(prior))
    check_development_metadata(root, dev)
    if dev["dataset_revision"] != split["dataset_revision"]:
        raise ValueError("Development dataset revision differs from the training split.")
    private_ids = private / "training_ids.json"
    registry = private / "training_set.json"
    old = read_json(registry) if registry.exists() or verify_only else None
    if private_ids.exists() or old is not None:
        ids = read_json(private_ids)
    else:
        ids = publish_json(private_ids, {n: prior.get(n) or f"inc_{uuid4().hex}" for n in names})
    if (
        set(ids) != set(names)
        or len(set(ids.values())) != len(names)
        or any(not re.fullmatch(r"inc_[a-f0-9]{32}", v) for v in ids.values())
        or any(ids[n] != v for n, v in prior.items())
    ):
        raise ValueError("Invalid private training ID mapping.")
    if old is not None:
        registered = [r["source_case"] for r in old["cases"]]
        require_training_cases(split, registered)
        if (
            old["purpose"] != "training_only"
            or old["split_sha256"] != digest(private / "splits/re1_ob_v1.json")
            or old["dataset_revision"] != split["dataset_revision"]
            or {r["source_case"]: r["incident_id"] for r in old["cases"]} != ids
        ):
            raise ValueError("Training registry disagrees with the split or blind IDs.")
    cases, hashes = [], {}
    for name in names:
        row = catalogue.loc[name]
        incident_id = ids[name]
        raw = private / "raw" / name / "metrics.parquet"
        folder = blind / incident_id
        metrics = folder / "metrics.parquet"
        manifest = folder / "incident.json"
        metadata = {
            "incident_id": incident_id,
            "application": "Online Boutique",
            "schema_version": 1,
            "modalities": ["metrics"],
        }
        frame = load_metrics(raw)
        verify_frame(frame, row)
        if old is None and name not in prior:
            folder.mkdir(exist_ok=True)
            if not metrics.exists():
                with TemporaryDirectory(dir=private) as staging:
                    pending = Path(staging) / "metrics.parquet"
                    export = frame.reset_index()
                    export.attrs = {}
                    export["time"] = frame.index.as_unit("s").asi8
                    export.to_parquet(pending, index=False)
                    try:
                        os.link(pending, metrics)
                    except FileExistsError:
                        pass
            if not manifest.exists():
                publish_json(manifest, metadata)
        if read_json(manifest) != metadata:
            raise ValueError("Blind metadata differs from the label-free schema.")
        pd.testing.assert_frame_equal(frame, load_metrics(metrics))
        for path in (raw, metrics, manifest):
            key = path.relative_to(root).as_posix()
            hashes[key] = digest(path)
            if name in prior and dev["file_sha256"][key] != hashes[key]:
                raise ValueError("Previously inspected development data changed.")
        cases.append(
            {
                "source_case": name,
                "incident_id": incident_id,
                "root_cause_service": row.root_cause_service,
                "fault": row.fault,
                "inject_time": int(row.inject_time),
                "repetition": int(row.repetition),
                "scenario_group": f"{row.dataset}|{row.root_cause_service}|{row.fault}",
            }
        )
    result = {
        "purpose": "training_only",
        "dataset_revision": split["dataset_revision"],
        "split_sha256": digest(private / "splits/re1_ob_v1.json"),
        "index_sha256": split["provenance"]["index_sha256"],
        "cases": cases,
        "file_sha256": hashes,
    }
    if (old if old is not None else publish_json(registry, result)) != result:
        raise ValueError("Prepared training inputs differ from the existing registry.")
    groups = {c["scenario_group"] for c in cases}
    print(f"Verified {len(cases)} training incidents across {len(groups)} scenarios.")
    print(f"Reused {len(prior)} development IDs. Verified {len(hashes)} file hashes.")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--download-plan", action="store_true", help="Print guarded transfer inputs")
    mode.add_argument("--verify-only", action="store_true", help="Check existing data offline")
    args = parser.parse_args()
    split, names = training_plan(ROOT)
    if args.download_plan:
        print(json.dumps({"source_cases": names, "dataset_revision": split["dataset_revision"]}))
    else:
        prepare(ROOT, split, names, verify_only=args.verify_only)


if __name__ == "__main__":
    main()
