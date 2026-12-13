"""Plan/prepare a six-incident development set; never supply labels to detection."""

import argparse
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pandas as pd

from rootiq.data import load_metrics

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "data/private"
PLAN = PRIVATE / "development_selection.json"
REGISTRY = PRIVATE / "development_set.json"


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def plan_development_set() -> dict:
    """Select by metadata coverage, before observing additional metric values."""
    initial = json.loads((PRIVATE / "initial_incident.json").read_text(encoding="utf-8"))
    index_path = PRIVATE / "raw/cases.parquet"
    expected = initial["file_sha256"]["data/private/raw/cases.parquet"]
    if checksum(index_path) != expected:
        raise ValueError("Pinned dataset index has changed.")
    index = pd.read_parquet(index_path)
    subset = index.loc[index.dataset.eq("RE1-OB")]
    selections = [initial["source_case"]]
    for service, fault in [
        ("cartservice", "mem"),
        ("checkoutservice", "delay"),
        ("currencyservice", "loss"),
        ("productcatalogservice", "disk"),
        ("cartservice", "cpu"),
    ]:
        found = subset.loc[
            subset.root_cause_service.eq(service) & subset.fault.eq(fault) & subset.repetition.eq(1)
        ]
        if len(found) != 1:
            raise ValueError(f"Expected exactly one verified case for {service}/{fault}.")
        selections.append(str(found.iloc[0]["case"]))
    records = []
    for name in selections:
        row = subset.loc[subset["case"].eq(name)].iloc[0]
        records.append(
            {
                "source_case": name,
                "dataset": "RE1-OB",
                "root_cause_service": str(row.root_cause_service),
                "fault": str(row.fault),
                "repetition": int(row.repetition),
                "inject_time": int(row.inject_time),
                "scenario_group": f"RE1-OB|{row.root_cause_service}|{row.fault}",
            }
        )
    proposed = {
        "purpose": "development_only",
        "dataset_revision": initial["dataset_revision"],
        "index_sha256": expected,
        "selection": "metadata coverage, no metric-based selection",
        "exclude_scenario_groups_from_future_test": sorted({r["scenario_group"] for r in records}),
        "cases": records,
    }
    if PLAN.exists():
        existing = json.loads(PLAN.read_text(encoding="utf-8"))
        if existing != proposed:
            raise ValueError("Existing development selection differs; refusing to replace it.")
        return existing
    PLAN.write_text(json.dumps(proposed, indent=2), encoding="utf-8")
    return proposed


def prepare(plan: dict) -> None:
    if REGISTRY.exists():
        registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
        if registry["selection_sha256"] != checksum(PLAN):
            raise ValueError("Development selection changed after preparation.")
        for relative, expected in registry["file_sha256"].items():
            path = (ROOT / relative).resolve()
            if not path.is_relative_to(ROOT) or checksum(path) != expected:
                raise ValueError("Prepared development file is missing or changed.")
        print(f"Verified {len(registry['cases'])} existing development incidents.")
        return
    initial = json.loads((PRIVATE / "initial_incident.json").read_text(encoding="utf-8"))
    cases, hashes = [], {}
    for selected in plan["cases"]:
        source = PRIVATE / "raw" / selected["source_case"]
        metrics_path, onset_path = source / "metrics.parquet", source / "inject_time.txt"
        frame = load_metrics(metrics_path)
        if int(onset_path.read_text(encoding="utf-8").strip()) != selected["inject_time"]:
            raise ValueError("Onset disagrees with pinned metadata.")
        if selected["source_case"] == initial["source_case"]:
            incident_id = initial["incident_id"]
            blind_dir = ROOT / "data/blind" / incident_id
            expected = initial["file_sha256"][
                (blind_dir / "metrics.parquet").relative_to(ROOT).as_posix()
            ]
            if checksum(blind_dir / "metrics.parquet") != expected:
                raise ValueError("Original blind incident changed.")
        else:
            incident_id = f"inc_{uuid4().hex}"
            blind_dir = ROOT / "data/blind" / incident_id
            blind_dir.mkdir(parents=True, exist_ok=False)
            export = frame.reset_index()
            export.attrs = {}
            export["time"] = frame.index.as_unit("s").asi8
            export.to_parquet(blind_dir / "metrics.parquet", index=False)
            (blind_dir / "incident.json").write_text(
                json.dumps(
                    {
                        "incident_id": incident_id,
                        "application": "Online Boutique",
                        "schema_version": 1,
                        "modalities": ["metrics"],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        pd.testing.assert_frame_equal(frame, load_metrics(blind_dir / "metrics.parquet"))
        cases.append({"incident_id": incident_id, **selected})
        for path in (
            metrics_path,
            onset_path,
            blind_dir / "metrics.parquet",
            blind_dir / "incident.json",
        ):
            hashes[path.relative_to(ROOT).as_posix()] = checksum(path)
    REGISTRY.write_text(
        json.dumps(
            {
                "purpose": "development_only",
                "dataset_revision": plan["dataset_revision"],
                "selection_sha256": checksum(PLAN),
                "cases": cases,
                "file_sha256": hashes,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Prepared {len(cases)} blind development incidents; labels remain private.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    plan = plan_development_set()
    if args.plan_only:
        print(f"Development selection recorded: {len(plan['cases'])} cases, five fault categories.")
    else:
        prepare(plan)


if __name__ == "__main__":
    main()
