"""Generate the development-only EDA report from the existing local incident.

No downloads, model fitting, raw-data changes, or writes outside RootIQ.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from rootiq.data import load_metrics, summarize_metrics
from rootiq.eda import analyse_incident, benchmark_coverage
from rootiq.eda.report import narrative, render_figures, write_html_report

ROOT = Path(__file__).resolve().parents[1]


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def clean_json(value):
    """Serialize missing numeric descriptors as JSON null rather than NaN."""
    if isinstance(value, dict):
        return {str(key): clean_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_json(item) for item in value]
    if isinstance(value, (float, np.floating)):
        return float(value) if np.isfinite(value) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bootstrap-reps", type=int, default=500)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    # Matplotlib/font caches and temporary artifacts stay inside the approved project.
    for setting, subdirectory in [
        ("MPLCONFIGDIR", ".cache/matplotlib"),
        ("TEMP", ".cache/temp"),
        ("TMP", ".cache/temp"),
    ]:
        directory = ROOT / subdirectory
        directory.mkdir(parents=True, exist_ok=True)
        os.environ[setting] = str(directory)

    manifest_path = ROOT / "data/private/initial_incident.json"
    provenance = json.loads(manifest_path.read_text(encoding="utf-8"))
    if provenance["purpose"] != "development_only":
        raise ValueError("This label-aware EDA command must not inspect a held-out incident.")
    paths = [ROOT / relative for relative in provenance["file_sha256"]]
    for path in paths:
        if not path.resolve().is_relative_to(ROOT):
            raise ValueError("An input path escapes RootIQ.")
        expected = provenance["file_sha256"][path.relative_to(ROOT).as_posix()]
        if digest(path) != expected:
            raise ValueError(f"Input integrity check failed: {path.name}")
    before_hashes = {path: digest(path) for path in [manifest_path, *paths]}

    started = perf_counter()
    metrics_path = ROOT / "data/blind" / provenance["incident_id"] / "metrics.parquet"
    if not metrics_path.resolve().is_relative_to(ROOT):
        raise ValueError("Incident path escapes RootIQ.")
    frame = load_metrics(metrics_path)
    onset = pd.to_datetime(provenance["ground_truth"]["inject_time"], unit="s", utc=True)
    result = analyse_incident(frame, onset, bootstrap_reps=args.bootstrap_reps, seed=args.seed)
    index = pd.read_parquet(ROOT / "data/private/raw/cases.parquet")
    coverage = benchmark_coverage(index)

    output = ROOT / "reports/generated/eda_initial"
    tables = output / "tables"
    tables.mkdir(parents=True, exist_ok=True)
    coverage.to_csv(tables / "benchmark_coverage.csv", index=False)
    pd.crosstab(index.suite, index.fault).to_csv(tables / "catalogue_fault_counts.csv")
    result.statistics.to_csv(tables / "metric_statistics.csv")
    result.sensitivity.to_csv(tables / "window_sensitivity.csv", index=False)
    result.strong_pairs.to_csv(tables / "strong_correlations.csv", index=False)
    for name, matrix in result.correlations.items():
        matrix.to_csv(tables / f"spearman_{name}.csv")

    figures = render_figures(
        result, coverage, provenance["ground_truth"]["root_cause_service"], output / "figures"
    )
    elapsed = perf_counter() - started
    available_scope = index.loc[index.dataset.eq("RE1-OB")]
    summary = {
        "scope": "one development incident; metadata context for the complete local catalogue",
        "incident_id": provenance["incident_id"],
        "dataset_revision": provenance["dataset_revision"],
        "catalogue_incidents": len(index),
        "telemetry_incidents_analysed": 1,
        "re1_ob_scenario_groups": len(available_scope.groupby(["root_cause_service", "fault"])),
        "known_injection_utc": onset.isoformat(),
        "reference_window": "[injection - 10 minutes, injection)",
        "comparison_window": "[injection, injection + 10 minutes)",
        "reference_rows": len(result.reference),
        "comparison_rows": len(result.comparison),
        "bootstrap_repetitions": result.bootstrap_reps,
        "bootstrap_block_rows": result.block_rows,
        "seed": result.seed,
        "analysis_and_render_seconds": elapsed,
        "quality": summarize_metrics(frame),
        "findings": narrative(result),
        "software": {"numpy": np.__version__, "pandas": pd.__version__},
        "input_sha256": {
            path.relative_to(ROOT).as_posix(): value for path, value in before_hashes.items()
        },
    }
    (output / "summary.json").write_text(
        json.dumps(clean_json(summary), indent=2, allow_nan=False), encoding="utf-8"
    )
    report = write_html_report(result, coverage, provenance, figures, output, elapsed)
    if any(digest(path) != value for path, value in before_hashes.items()):
        raise RuntimeError("An input file changed during EDA.")
    print(f"Report: {report}")
    print(f"Analysed {len(frame):,} timestamps and {len(frame.columns)} metric columns.")
    print(f"Matched windows: {len(result.reference)} before / {len(result.comparison)} after.")
    print(f"Produced {len(figures)} figures and {len(list(tables.glob('*.csv')))} CSV tables.")
    print(f"Analysis and figure generation: {elapsed:.2f} seconds.")
    print("Verified: raw files, blind telemetry, and private manifest are unchanged.")
    for finding in narrative(result):
        print(f"- {finding}")


if __name__ == "__main__":
    main()
