"""Run a known-onset development smoke test, keeping labels outside the detector."""

import hashlib
import html
import json
import os
from pathlib import Path
from time import perf_counter

import pandas as pd

from rootiq.data import load_metrics
from rootiq.detection import DetectorConfig, StatisticalDetector
from rootiq.evaluation.splits import load_frozen_split, require_training_cases
from rootiq.ranking import rank_services

ROOT = Path(__file__).resolve().parents[1]


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def records(frame: pd.DataFrame) -> list[dict]:
    return json.loads(frame.to_json(orient="records"))


def enforce_training_split(cases: list[dict], dataset_revision: str) -> dict[str, str]:
    """Check membership before reading or hashing per-incident telemetry."""
    split_path = ROOT / "data/private/splits/re1_ob_v1.json"
    if not split_path.exists():
        raise ValueError("Create the frozen split with scripts/create_scenario_split.py first.")
    saved = load_frozen_split(split_path)
    if saved["dataset_revision"] != dataset_revision:
        raise ValueError("Development cases use a different dataset revision from the split.")
    for path, expected in [
        (ROOT / "data/private/development_selection.json", saved["provenance"]["exposure_sha256"]),
        (ROOT / "configs/scenario_split.json", saved["provenance"]["configuration_sha256"]),
        (ROOT / "data/private/raw/cases.parquet", saved["provenance"]["index_sha256"]),
    ]:
        if checksum(path) != expected:
            raise ValueError("Split inputs changed after freezing.")
    require_training_cases(saved, [case["source_case"] for case in cases])
    return {"split_manifest_sha256": checksum(split_path)}


def load_development_cases() -> tuple[list[dict], dict[str, str]]:
    private = ROOT / "data/private"
    registry = private / "development_set.json"
    if registry.exists():
        saved = json.loads(registry.read_text(encoding="utf-8"))
        if saved["purpose"] != "development_only":
            raise ValueError("Refusing to inspect non-development labels.")
        split_provenance = enforce_training_split(saved["cases"], saved["dataset_revision"])
        for relative, expected in saved["file_sha256"].items():
            path = (ROOT / relative).resolve()
            if not path.is_relative_to(ROOT) or checksum(path) != expected:
                raise ValueError("Development input integrity check failed.")
        return saved["cases"], {
            "registry_sha256": checksum(registry),
            "dataset_revision": saved["dataset_revision"],
            **split_provenance,
        }
    initial_path = private / "initial_incident.json"
    initial = json.loads(initial_path.read_text(encoding="utf-8"))
    if initial["purpose"] != "development_only":
        raise ValueError("Only a development incident may be inspected.")
    cases = [
        {
            "incident_id": initial["incident_id"],
            "source_case": initial["source_case"],
            **initial["ground_truth"],
        }
    ]
    split_provenance = enforce_training_split(cases, initial["dataset_revision"])
    for relative, expected in initial["file_sha256"].items():
        if checksum(ROOT / relative) != expected:
            raise ValueError("Initial input integrity check failed.")
    return cases, {
        "registry_sha256": checksum(initial_path),
        "dataset_revision": initial["dataset_revision"],
        **split_provenance,
    }


def plot_first_case(frame, onset, result, ranking, config, output) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    candidate = ranking.iloc[0]
    supporting = candidate.supporting_metrics
    metric = supporting[0] if supporting else result.metric_evidence.index[0]
    focus = frame.loc[
        (frame.index >= onset - pd.Timedelta(minutes=5))
        & (frame.index < onset + pd.Timedelta(minutes=5)),
        metric,
    ]
    minutes = (focus.index - onset).total_seconds() / 60
    fig, axes = plt.subplots(2, 1, figsize=(12, 7), constrained_layout=True)
    axes[0].plot(minutes, focus, color="#187d91", linewidth=1)
    axes[0].axvspan(-5, -1, alpha=0.1, color="#187d91", label="Fitted reference")
    axes[0].axvspan(-1, 0, alpha=0.12, color="#e5ae49", label="Normal check")
    axes[0].axvspan(0, 5, alpha=0.1, color="#ee8b49", label="Known-onset diagnosis")
    axes[0].axvline(0, linestyle="--", color="#aa3434")
    axes[0].set_title(f"First development incident: {metric}", loc="left")
    axes[0].set_ylabel("Recorded units")
    axes[0].legend(fontsize=8, loc="upper left")
    times = (result.scores.index - onset).total_seconds() / 60
    axes[1].plot(times, result.scores[metric], color="#187d91", label="Completed-bin score")
    flags = result.confirmed[metric]
    axes[1].scatter(
        times[flags],
        result.scores.loc[flags, metric],
        s=13,
        color="#c65337",
        label="Persistence confirmed",
    )
    axes[1].axhline(config.threshold, linestyle="--", color="#aa3434", label="Initial threshold")
    axes[1].set_title("Capped statistical evidence; score is not a probability", loc="left")
    axes[1].set_xlabel("Minutes relative to the known injection time")
    axes[1].set_ylabel("Evidence strength")
    axes[1].legend(fontsize=8)
    for axis in axes:
        axis.spines[["top", "right"]].set_visible(False)
        axis.grid(alpha=0.15)
    fig.savefig(output / "first_incident.png", dpi=145, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    for name, directory in [
        ("MPLCONFIGDIR", ".cache/matplotlib"),
        ("TEMP", ".cache/temp"),
        ("TMP", ".cache/temp"),
    ]:
        (ROOT / directory).mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(ROOT / directory)
    config_path = ROOT / "configs/statistical_baseline.json"
    protocol = json.loads(config_path.read_text(encoding="utf-8"))
    config = DetectorConfig(**protocol["detector"])
    cases, provenance = load_development_cases()
    output = ROOT / "reports/generated/statistical_baseline"
    artifacts = ROOT / "artifacts/statistical_baseline"
    output.mkdir(parents=True, exist_ok=True)
    artifacts.mkdir(parents=True, exist_ok=True)
    predictions = []
    for position, case in enumerate(cases):
        incident_id = case["incident_id"]
        path = (ROOT / "data/blind" / incident_id / "metrics.parquet").resolve()
        if not path.is_relative_to(ROOT):
            raise ValueError("Incident path escapes RootIQ.")
        input_hash = checksum(path)
        frame = load_metrics(path)
        onset = pd.to_datetime(case["inject_time"], unit="s", utc=True)
        normal_start = onset - pd.Timedelta(minutes=protocol["normal_check_minutes"])
        reference_start = normal_start - pd.Timedelta(minutes=protocol["reference_minutes"])
        post_end = onset + pd.Timedelta(minutes=protocol["post_minutes"])
        if frame.index.min() > reference_start or frame.index.max() < post_end:
            raise ValueError("Incident cannot cover the declared development protocol.")
        reference = frame.loc[(frame.index >= reference_start) & (frame.index < normal_start)]
        normal = frame.loc[(frame.index >= normal_start) & (frame.index < onset)]
        post = frame.loc[(frame.index >= onset) & (frame.index < post_end)]
        started = perf_counter()
        model = StatisticalDetector(config).fit(reference)
        normal_result, result = model.score(normal), model.score(post)
        severity, earliest = rank_services(result), rank_services(result, method="earliest")
        seconds = perf_counter() - started
        state = model.to_state()
        state_path = artifacts / f"{incident_id}.json"
        state_path.write_text(json.dumps(state, indent=2, allow_nan=False), encoding="utf-8")
        restored = StatisticalDetector.from_state(
            json.loads(state_path.read_text(encoding="utf-8"))
        )
        pd.testing.assert_frame_equal(result.metric_evidence, restored.score(post).metric_evidence)
        run_dir = output / incident_id
        run_dir.mkdir(parents=True, exist_ok=True)
        result.metric_evidence.to_csv(run_dir / "metric_evidence.csv")
        normal_result.metric_evidence.to_csv(run_dir / "normal_check_evidence.csv")
        severity.to_csv(run_dir / "service_ranking.csv", index=False)
        earliest.to_csv(run_dir / "earliest_ranking.csv", index=False)
        prediction = {
            "incident_id": incident_id,
            "protocol": protocol["protocol"],
            "score_type": "heuristic_suspicion",
            "candidate_count": len(severity),
            "reference_start": reference_start.isoformat(),
            "reference_end_exclusive": normal_start.isoformat(),
            "observation_end_exclusive": post_end.isoformat(),
            "abstained": not bool(severity.score.gt(0).any()),
            "candidates": records(severity),
            "earliest_candidates": records(earliest),
            "normal_check_alerted_bins": int(normal_result.confirmed.any(axis=1).sum()),
            "normal_check_total_bins": len(normal_result.confirmed),
            "normal_check_observed_bins": int(normal_result.bin_values.notna().any(axis=1).sum()),
            "processing_seconds": seconds,
            "input_sha256": input_hash,
            "config_sha256": checksum(config_path),
            "reference_state": state_path.relative_to(ROOT).as_posix(),
            "evidence": "metric_evidence.csv",
        }
        # Predictions are saved before ground-truth service/fault fields are joined.
        (run_dir / "diagnosis.json").write_text(
            json.dumps(prediction, indent=2, allow_nan=False), encoding="utf-8"
        )
        predictions.append(prediction)
        if position == 0:
            plot_first_case(frame, onset, result, severity, config, output)
        if checksum(path) != input_hash:
            raise RuntimeError("Input telemetry changed during analysis.")

    evaluations = []
    for case, prediction in zip(cases, predictions, strict=True):
        root = case["root_cause_service"]
        row = {
            "incident_id": case["incident_id"],
            "known_root_service": root,
            "fault": case["fault"],
            "candidate_count": prediction["candidate_count"],
            "abstained": prediction["abstained"],
            "top_candidate": prediction["candidates"][0]["service"]
            if not prediction["abstained"]
            else None,
            "normal_alerted_bins": prediction["normal_check_alerted_bins"],
            "normal_total_bins": prediction["normal_check_total_bins"],
            "processing_seconds": prediction["processing_seconds"],
        }
        for method, key in [("severity", "candidates"), ("earliest", "earliest_candidates")]:
            positive = [r for r in prediction[key] if r["score"] > 0]
            match = [i + 1 for i, candidate in enumerate(positive) if candidate["service"] == root]
            rank = match[0] if match else None
            row[f"{method}_root_rank"] = rank
            for k in (1, 3, 5):
                row[f"{method}_hit_at_{k}"] = bool(rank and rank <= k)
            row[f"{method}_reciprocal_rank"] = 1 / rank if rank else 0.0
        evaluations.append(row)
    evaluation = pd.DataFrame(evaluations)
    evaluation.to_csv(output / "development_results.csv", index=False)
    summary = {
        "scope": "development_smoke_test_only",
        "cases": len(evaluation),
        "fault_categories": sorted(evaluation.fault.unique()),
        "config": protocol,
        "provenance": {**provenance, "config_sha256": checksum(config_path)},
        "severity_hit_at_1": float(evaluation.severity_hit_at_1.mean()),
        "severity_hit_at_3": float(evaluation.severity_hit_at_3.mean()),
        "severity_mrr": float(evaluation.severity_reciprocal_rank.mean()),
        "earliest_hit_at_1": float(evaluation.earliest_hit_at_1.mean()),
        "earliest_mrr": float(evaluation.earliest_reciprocal_rank.mean()),
        "abstention_count": int(evaluation.abstained.sum()),
        "normal_checks_with_alerts": int(evaluation.normal_alerted_bins.gt(0).sum()),
        "normal_alerted_bins": int(evaluation.normal_alerted_bins.sum()),
        "normal_total_bins": int(evaluation.normal_total_bins.sum()),
        "median_processing_seconds": float(evaluation.processing_seconds.median()),
        "limitations": [
            "Known injection boundary is supplied by the experiment harness.",
            "Windows reset persistence separately for normal-check and post-fault analysis.",
            "Thresholds and aggregation are initial heuristics, not validation-selected.",
            "Development cases cannot establish held-out or production performance.",
            "Nonzero metric-confirmation bins are not dense anomaly-label F1 measurements.",
            "Catalogue components include infrastructure; all eligible components are ranked.",
        ],
    }
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8"
    )
    rows_html = evaluation.to_html(
        index=False, border=0, na_rep="—", float_format=lambda x: f"{x:.4g}"
    )
    page = (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        "<title>RootIQ statistical baseline</title>"
        "<style>body{font:16px/1.6 system-ui;color:#21374b;max-width:1300px;margin:30px auto;"
        "padding:20px}table{border-collapse:collapse;font-size:13px}td,th{padding:8px;border-bottom:"
        "1px solid #ddd;text-align:left}th{background:#eef5f7}img{max-width:100%}code{background:"
        "#eef5f7;padding:3px}.scroll{overflow-x:auto}</style>"
        "<h1>Statistical diagnosis baseline</h1>"
        f"<p>{len(evaluation)} development incidents. Four-minute reference, "
        "one-minute normal check, five-minute post-injection diagnosis. "
        "This is an oracle-onset smoke test, not held-out accuracy.</p>"
        f"<p>Completed {config.bin_seconds}-second bins; {config.persistence_bins} consecutive "
        f"exceedances; initial threshold {config.threshold:g}. "
        "Constant-reference changes are bounded "
        "categorical evidence. Scores are not probabilities.</p>"
        f"<p><strong>Normal-check limitation:</strong> "
        f"{summary['normal_checks_with_alerts']} of {len(evaluation)} pre-injection checks "
        f"contain alerts ({summary['normal_alerted_bins']} of {summary['normal_total_bins']} "
        "completed bins). This fixed-reference baseline needs false-alert investigation "
        "before live monitoring. These bins are temporally dependent.</p>"
        '<img src="first_incident.png" alt="Reference windows and confirmed statistical evidence">'
        '<h2>Per-case development checks</h2><div class="scroll">' + rows_html + "</div>"
        "<p>Root ranks receive credit only when the root has positive evidence. Failed/abstained "
        "diagnoses receive no ranking credit. Normal-period columns count bins with at least one "
        "confirmed excursion; they are not a calibrated production false-alarm rate.</p>"
        "<h2>Artifacts and limitations</h2><p>Each opaque incident directory "
        "contains diagnosis JSON, "
        "service rankings, and referenced metric evidence. Reference states are stored separately "
        "under <code>artifacts/statistical_baseline</code> and were round-trip verified. "
        "Ground truth is read only by preparation and this evaluation harness, "
        "never by the detector.</p>"
        "<ul>"
        + "".join(f"<li>{html.escape(item)}</li>" for item in summary["limitations"])
        + "</ul>"
        '<p><a href="development_results.csv">Results CSV</a> · '
        '<a href="summary.json">Protocol and run summary</a></p></html>'
    )
    (output / "index.html").write_text(page, encoding="utf-8")
    print(
        evaluation[
            [
                "fault",
                "known_root_service",
                "top_candidate",
                "severity_root_rank",
                "earliest_root_rank",
                "normal_alerted_bins",
                "normal_total_bins",
            ]
        ].to_string(index=False)
    )
    print(f"Report: {output / 'index.html'}")
    print(f"Scope: {len(cases)} DEVELOPMENT cases. No held-out performance claim.")


if __name__ == "__main__":
    main()
