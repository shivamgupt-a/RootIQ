"""Prepare one development incident; keep labels in data/private only.

This is a trusted preparation command, not part of the diagnosis engine.
Reruns verify the existing files instead of silently changing dataset revisions.
"""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import pandas as pd
from huggingface_hub import HfApi, hf_hub_download

from rootiq.data import load_metrics

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "data" / "private"
BLIND = ROOT / "data" / "blind"
CACHE = ROOT / ".cache" / "huggingface"
MANIFEST = PRIVATE / "initial_incident.json"
REPOSITORY = "phamquiluan/RCAEval"


def checksum(path: Path) -> str:
    """Hash a file without loading the complete file into memory."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_existing(manifest: dict) -> None:
    """Reject accidental changes to the pinned source or blind data."""
    for relative_path, expected in manifest["file_sha256"].items():
        path = ROOT / relative_path
        if not path.is_file() or checksum(path) != expected:
            raise ValueError(f"Missing or changed prepared file: {relative_path}")
    load_metrics(BLIND / manifest["incident_id"] / "metrics.parquet")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", choices=["huggingface", "curl"], default="huggingface")
    parser.add_argument("--revision", help="An exact 40-character dataset commit hash")
    parser.add_argument("--local-only", action="store_true", help="Use manually fetched raw files")
    args = parser.parse_args()
    if args.revision and not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        parser.error("--revision must be a complete lowercase commit hash.")
    if args.local_only and not args.revision:
        parser.error("--local-only requires the exact --revision of the downloaded files.")
    PRIVATE.mkdir(parents=True, exist_ok=True)
    if MANIFEST.exists():
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if args.revision and manifest["dataset_revision"] != args.revision:
            raise ValueError("Requested revision differs from the prepared incident.")
        verify_existing(manifest)
        print(f"Verified existing development incident: {manifest['incident_id']}")
        return

    def curl_fetch(url: str, destination: Path | None = None) -> str:
        # Windows curl uses the native TLS stack. Certificate verification stays enabled.
        command = [
            "curl.exe",
            "--http1.1",
            "--tls-max",
            "1.2",
            "--fail",
            "--location",
            "--silent",
            "--show-error",
            "--connect-timeout",
            "15",
            "--max-time",
            "60",
        ]
        if destination is not None:
            destination.parent.mkdir(parents=True, exist_ok=True)
            command.extend(["--output", str(destination)])
        try:
            result = subprocess.run([*command, url], check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as error:
            raise RuntimeError(f"Dataset transfer failed: {error.stderr.strip()}") from error
        return result.stdout

    if args.revision:
        revision = args.revision
    elif args.transport == "curl":
        metadata = json.loads(curl_fetch(f"https://huggingface.co/api/datasets/{REPOSITORY}"))
        revision = metadata.get("sha")
    else:
        revision = HfApi(token=False).dataset_info(REPOSITORY).sha
    if not revision:
        raise RuntimeError("Could not resolve the dataset revision.")

    def download(filename: str) -> Path:
        if args.local_only:
            destination = PRIVATE / "raw" / filename
            if not destination.is_file():
                raise FileNotFoundError(f"Manually fetch the pinned file first: {destination}")
            return destination
        if args.transport == "curl":
            destination = PRIVATE / "raw" / filename
            url = (
                f"https://huggingface.co/datasets/{REPOSITORY}/resolve/{revision}/{quote(filename)}"
            )
            curl_fetch(url, destination)
            return destination
        return Path(
            hf_hub_download(
                repo_id=REPOSITORY,
                repo_type="dataset",
                revision=revision,
                filename=filename,
                local_dir=PRIVATE / "raw",
                cache_dir=CACHE,
                token=False,
            )
        )

    index_path = download("cases.parquet")
    index = pd.read_parquet(index_path)
    required = {"case", "dataset", "root_cause_service", "fault", "repetition", "inject_time"}
    if not required.issubset(index.columns):
        raise ValueError(f"Dataset index is missing columns: {sorted(required - set(index))}")
    candidates = index.loc[index["dataset"].eq("RE1-OB")].sort_values("case")
    if candidates.empty:
        raise ValueError("No RE1-OB cases found in the dataset index.")
    selected = candidates.iloc[0]
    source_case = str(selected["case"])
    if not source_case or "/" in source_case or "\\" in source_case or source_case in {".", ".."}:
        raise ValueError("Unexpected source case name.")

    source_metrics = download(f"{source_case}/metrics.parquet")
    onset_file = download(f"{source_case}/inject_time.txt")
    onset = int(onset_file.read_text(encoding="utf-8").strip())
    if onset != int(selected["inject_time"]):
        raise ValueError("Injection timestamp disagrees with the pinned case index.")
    metrics = load_metrics(source_metrics)

    incident_id = f"inc_{uuid4().hex}"
    blind_dir = BLIND / incident_id
    blind_dir.mkdir(parents=True, exist_ok=False)
    blind_metrics = blind_dir / "metrics.parquet"
    prepared = metrics.reset_index()
    prepared.attrs = {}
    prepared["time"] = metrics.index.as_unit("s").asi8
    prepared.to_parquet(blind_metrics, index=False)
    blind_manifest = blind_dir / "incident.json"
    blind_manifest.write_text(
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

    manifest = {
        "incident_id": incident_id,
        "purpose": "development_only",
        "repository": REPOSITORY,
        "dataset_revision": revision,
        "download_transport": "manual-local" if args.local_only else args.transport,
        "source_case": source_case,
        "ground_truth": {
            "root_cause_service": str(selected["root_cause_service"]),
            "fault": str(selected["fault"]),
            "repetition": int(selected["repetition"]),
            "inject_time": onset,
        },
        "file_sha256": {
            path.relative_to(ROOT).as_posix(): checksum(path)
            for path in (index_path, source_metrics, onset_file, blind_metrics, blind_manifest)
        },
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    verify_existing(manifest)
    print(f"Prepared one development incident: {incident_id}")
    print("Labels and source identifiers remain in data/private.")


if __name__ == "__main__":
    main()
