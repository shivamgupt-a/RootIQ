"""Produce local evidence-linked HTML and JSON for the verified RE2 final run."""

from pathlib import Path

import pandas as pd
from prepare_re2_test_set import PREDICTIONS_PATH, REGISTRY_PATH
from prepare_training_set import digest, read_json
from run_re2_test import run as verify_test

from rootiq.data import load_metrics
from rootiq.diagnosis import explain_scores
from rootiq.diagnosis_report import write_reports
from rootiq.evaluation.re2_test import FIELDS

ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = Path("reports/generated/re2_diagnosis")


def build_reports(root, summary, tables):
    # Reuse the verifier's fresh scores. Never pass its labelled evaluation tables on.
    blind = {
        name: tables[name].groupby("incident_id", sort=False).indices
        for name in ("rankings", "service_evidence", "metric_evidence")
    }
    registry = read_json(root / REGISTRY_PATH)
    batch = read_json(root / PREDICTIONS_PATH)
    if (
        digest(root / REGISTRY_PATH) != summary["registry_sha256"]
        or digest(root / PREDICTIONS_PATH) != summary["predictions_sha256"]
    ):
        raise ValueError("RE2 records changed after verification.")
    reports, replay = [], []
    for case in registry["cases"]:
        identifier = case["incident_id"]
        path = Path("data/blind") / identifier / "metrics.parquet"
        metrics = load_metrics(root / path)
        if digest(root / path) != registry["file_sha256"][path.as_posix()]:
            raise ValueError("Blind metrics changed during diagnosis.")
        onset = pd.Timestamp(case["inject_time"], unit="s", tz="UTC")
        # An all-missing recording can have no per-metric rows.
        scores = {
            name: tables[name].iloc[indices.get(identifier, [])].drop(columns="incident_id")
            for name, indices in blind.items()
        }
        report = explain_scores(identifier, metrics, onset, scores)
        report["provenance"] = {
            "metrics_sha256": registry["file_sha256"][path.as_posix()],
            "predictions_sha256": summary["predictions_sha256"],
            "protocol_sha256": summary["protocol_sha256"],
        }
        reports.append(report)
        for row in report["services"]:
            replay.append({"incident_id": identifier, **{field: row[field] for field in FIELDS}})
    if replay != batch["rankings"]:
        raise ValueError("Diagnoses disagree with the frozen blind predictions.")
    return reports


def run(root):
    reports = build_reports(root, *verify_test(root, verify_only=True))
    write_reports(root / REPORT_PATH, reports)
    return reports


def main():
    reports = run(ROOT)
    print(
        f"Verified {len(reports)} incidents and {sum(len(r['services']) for r in reports)} "
        "service rankings against the saved predictions."
    )
    print(ROOT / REPORT_PATH / "index.html")


if __name__ == "__main__":
    main()
