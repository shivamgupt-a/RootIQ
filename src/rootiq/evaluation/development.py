"""Check development labels and their blind file bindings before retrospective analysis."""

import hashlib
import json
import re
from pathlib import Path

import pandas as pd

from rootiq.data import load_metrics
from rootiq.evaluation.splits import require_training_cases, verified_project_split


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_development_metadata(root: Path, saved: dict) -> list[dict]:
    """Validate the exact file inventory without opening any incident telemetry."""
    if saved.get("purpose") != "development_only":
        raise ValueError("Expected development-only inputs.")
    private = root / "data/private"
    expected = set()
    if "cases" in saved:
        selection_path = private / "development_selection.json"
        selection = json.loads(selection_path.read_text(encoding="utf-8"))
        cases = saved["cases"]
        labels = [{k: v for k, v in case.items() if k != "incident_id"} for case in cases]
        if (
            saved["selection_sha256"] != checksum(selection_path)
            or saved["dataset_revision"] != selection["dataset_revision"]
            or labels != selection["cases"]
        ):
            raise ValueError("Development labels disagree with the selected incidents.")
        index_digest = selection["index_sha256"]
    else:
        cases = [
            {
                **saved["ground_truth"],
                "source_case": saved["source_case"],
                "incident_id": saved["incident_id"],
            }
        ]
        expected.add("data/private/raw/cases.parquet")
        index_digest = saved["file_sha256"]["data/private/raw/cases.parquet"]

    index_path = private / "raw/cases.parquet"
    if checksum(index_path) != index_digest:
        raise ValueError("Development catalogue checksum mismatch.")
    catalogue = pd.read_parquet(index_path).set_index("case")
    index = catalogue.loc[catalogue.dataset.eq("RE1-OB")]
    if "cases" not in saved and cases[0]["source_case"] != index.index.min():
        raise ValueError("The initial source differs from the pinned first incident.")
    ids_path = private / "training_ids.json"
    ids = json.loads(ids_path.read_text(encoding="utf-8")) if ids_path.exists() else None
    if not cases or len({c["incident_id"] for c in cases}) != len(cases):
        raise ValueError("Development IDs must be nonempty and unique.")
    for case in cases:
        name, incident_id = case["source_case"], case["incident_id"]
        if name not in index.index or not re.fullmatch(r"inc_[a-f0-9]{32}", incident_id):
            raise ValueError("Invalid development case or incident ID.")
        if ids is not None and ids.get(name) != incident_id:
            raise ValueError("Blind incident ID disagrees with the training mapping.")
        for key in ("root_cause_service", "fault", "repetition", "inject_time"):
            if case[key] != index.at[name, key]:
                raise ValueError("Development labels disagree with the pinned catalogue.")
        expected.update(
            {
                f"data/private/raw/{name}/metrics.parquet",
                f"data/private/raw/{name}/inject_time.txt",
                f"data/blind/{incident_id}/metrics.parquet",
                f"data/blind/{incident_id}/incident.json",
            }
        )
    if set(saved["file_sha256"]) != expected:
        raise ValueError("Development file inventory differs from the approved cases.")
    return cases


def verify_development_inputs(root: Path, saved: dict) -> list[dict]:
    """Bind each blind measurement to its approved source, including before ID registration."""
    if (root / "data/private/splits/re1_ob_v1.json").exists():
        split = verified_project_split(root)
        require_training_cases(split, [c["source_case"] for c in saved.get("cases", [saved])])
        if saved["dataset_revision"] != split["dataset_revision"]:
            raise ValueError("Development revision differs from the frozen split.")
    cases = check_development_metadata(root, saved)
    for relative, expected in saved["file_sha256"].items():
        path = root / relative
        if path.resolve() != path or not path.is_file() or checksum(path) != expected:
            raise ValueError(f"Missing or changed prepared file: {relative}")
    for case in cases:
        raw = root / "data/private/raw" / case["source_case"]
        blind = root / "data/blind" / case["incident_id"]
        if int((raw / "inject_time.txt").read_text(encoding="utf-8")) != case["inject_time"]:
            raise ValueError("Development onset differs from the pinned source.")
        if not load_metrics(raw / "metrics.parquet").equals(
            load_metrics(blind / "metrics.parquet")
        ):
            raise ValueError("Blind measurements differ from the assigned source.")
    return cases
