"""Compare two fixed detectors on the same 75 assigned training incidents."""

import json
import os
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import numpy as np
import pandas as pd
from prepare_training_set import digest, prepare, training_plan

from rootiq.data import load_metrics
from rootiq.detection import DetectorConfig, StatisticalDetector
from rootiq.detection.isolation_forest import ServiceIsolationForest
from rootiq.detection.statistical import json_safe_records
from rootiq.evaluation.comparison_report import paired_intervals, render_comparison
from rootiq.evaluation.windows import incident_windows
from rootiq.ranking import rank_services

ROOT = Path(__file__).resolve().parents[1]


def match_coverage(windows, config):
    """Use the same available service vector for both methods when samples are missing."""
    if all(not frame.isna().any().any() for frame in windows):
        return windows
    fitted = StatisticalDetector(config).fit(windows[0])
    profile = fitted.reference
    supported = profile[~profile.policy.isin(["unsupported_metric", "insufficient_reference"])]
    paired = [frame.copy() for frame in windows]
    for _, metrics in supported.groupby("component"):
        for frame in paired:
            values = frame[metrics.index]
            frame.loc[values.isna().any(axis=1), metrics.index] = np.nan
    return paired


def paired_coverage(statistical, isolation, candidates):
    """Require matching service availability for every completed bin."""
    services = statistical.metric_evidence.component
    available = statistical.scores.notna().T.groupby(services).any().T
    available = available.loc[:, sorted(candidates)]
    if not available.equals(isolation.strength.notna()):
        raise ValueError("Candidate availability differs between methods.")
    return available.mean()


def predict(frame, onset, protocol, forest_settings):
    config = DetectorConfig(**protocol["detector"])
    started = perf_counter()
    reference, normal, post = match_coverage(incident_windows(frame, onset, protocol), config)
    baseline = StatisticalDetector(config).fit(reference)
    prepared = perf_counter()
    quiet, active = baseline.score(normal), baseline.score(post)
    stats_rank = rank_services(active)
    stats_seconds = perf_counter() - prepared
    forest_start = perf_counter()
    # Each timer includes preparing both monitoring windows. Reusing the
    # statistical outputs here would charge their binning to just one method.
    reference_bins = baseline.completed_bins(reference, baseline.reference_end)
    forest = ServiceIsolationForest(config, **forest_settings).fit(
        reference_bins, baseline.reference
    )
    normal_bins = baseline.completed_bins(normal, normal.index.max())
    post_bins = baseline.completed_bins(post, post.index.max())
    forest_quiet = forest.score(normal_bins)
    forest_active = forest.score(post_bins)
    forest_seconds = perf_counter() - forest_start
    if not normal_bins[quiet.bin_values.columns].equals(quiet.bin_values) or not post_bins[
        active.bin_values.columns
    ].equals(active.bin_values):
        raise ValueError("The methods received different measurements.")
    # In this comparison coverage means the fraction of bins with a usable
    # service signal. The original development report averages metric coverage.
    paired_coverage(quiet, forest_quiet, stats_rank.service)
    coverage = paired_coverage(active, forest_active, stats_rank.service)
    stats_rank["coverage"] = stats_rank.service.map(coverage)
    results = []
    for name, rank, flags, seconds in [
        ("statistical", stats_rank, quiet.confirmed, stats_seconds),
        ("isolation_forest", forest_active.ranking, forest_quiet.confirmed, forest_seconds),
    ]:
        results.append(
            {
                "method": name,
                "ranking": json_safe_records(
                    rank[["service", "score", "coverage", "first_confirmation_utc"]]
                ),
                "normal_alert_bins": int(flags.any(axis=1).sum()),
                "normal_bins": len(flags),
                "reference_bins": len(reference_bins),
                "post_bins": len(active.bin_values),
                "shared_preparation_seconds": prepared - started,
                "method_seconds": seconds,
                "processing_seconds": prepared - started + seconds,
            }
        )
    return results


def evaluate(prediction, case):
    ranking = prediction["ranking"]
    positives = [r for r in ranking if r["score"] > 0]
    root = case["root_cause_service"]
    root_rank = next((i for i, r in enumerate(positives, 1) if r["service"] == root), None)
    return {
        **{k: v for k, v in prediction.items() if k != "ranking"},
        "fault": case["fault"],
        "root_service": root,
        "scenario_group": case["scenario_group"],
        "candidate_count": len(ranking),
        "top_candidate": positives[0]["service"] if positives else None,
        "root_rank": root_rank,
        "hit_at_1": root_rank == 1,
        "hit_at_3": root_rank is not None and root_rank <= 3,
        "rr": 1 / root_rank if root_rank else 0.0,
        "abstained": not positives,
        "top_tie": bool(len(positives) > 1 and positives[0]["score"] == positives[1]["score"]),
        "normal_alert": prediction["normal_alert_bins"] > 0,
        "mean_candidate_coverage": float(np.mean([r["coverage"] for r in ranking])),
    }


def main():
    split, names = training_plan(ROOT)
    registry = prepare(ROOT, split, names, verify_only=True)
    cases = {r["incident_id"]: r for r in registry["cases"]}
    config = ROOT / "configs/statistical_baseline.json"
    forest = ROOT / "configs/isolation_forest.json"
    hashes = {p.name: digest(p) for p in (config, forest)}
    registry_path = ROOT / "data/private/training_set.json"
    registry_digest = digest(registry_path)
    protocol, settings = [json.loads(p.read_text(encoding="utf-8")) for p in (config, forest)]
    output = ROOT / "reports/generated/training_comparison"
    output.mkdir(exist_ok=True, parents=True)
    pending = output / f".{uuid4().hex}.jsonl"
    saved = output / "predictions.jsonl"
    try:
        with pending.open("x", encoding="utf-8") as stream:
            for count, (incident_id, case) in enumerate(cases.items(), 1):
                relative = f"data/blind/{incident_id}/metrics.parquet"
                frame = load_metrics(ROOT / relative)
                if digest(ROOT / relative) != registry["file_sha256"][relative]:
                    raise ValueError("Blind measurements changed during the comparison.")
                onset = pd.Timestamp(case["inject_time"], unit="s", tz="UTC")
                for prediction in predict(frame, onset, protocol, settings):
                    prediction["incident_id"] = incident_id
                    stream.write(json.dumps(prediction, allow_nan=False) + "\n")
                if count % 15 == 0:
                    print(f"Scored {count}/{len(cases)} paired training incidents.", flush=True)
        if hashes != {p.name: digest(p) for p in (config, forest)} or (
            registry_digest != digest(registry_path)
        ):
            raise ValueError("Comparison inputs changed during the run.")
        # Read our own completed prediction file before joining any labels.
        predictions = [
            json.loads(line) for line in pending.read_text(encoding="utf-8").splitlines()
        ]
        os.replace(pending, saved)
    finally:
        pending.unlink(missing_ok=True)
    rows = pd.DataFrame([evaluate(p, cases[p["incident_id"]]) for p in predictions])
    rows.to_csv(output / "incident_results.csv", index=False)
    scenarios = (
        rows.groupby(["method", "scenario_group"])
        .agg(
            incidents=("rr", "size"),
            top1=("hit_at_1", "mean"),
            mrr=("rr", "mean"),
            normal_checks_with_alerts=("normal_alert", "sum"),
        )
        .reset_index()
    )
    scenarios.to_csv(output / "scenario_results.csv", index=False)
    intervals = paired_intervals(scenarios)
    summary = (
        rows.groupby("method")
        .agg(
            incidents=("incident_id", "size"),
            scenarios=("scenario_group", "nunique"),
            root_first=("hit_at_1", "sum"),
            root_top3=("hit_at_3", "sum"),
            mrr=("rr", "mean"),
            abstentions=("abstained", "sum"),
            tied_first=("top_tie", "sum"),
            checks_with_alerts=("normal_alert", "sum"),
            alerted_bins=("normal_alert_bins", "sum"),
            normal_bins=("normal_bins", "sum"),
            mean_candidate_coverage=("mean_candidate_coverage", "mean"),
            median_method_seconds=("method_seconds", "median"),
            median_processing_seconds=("processing_seconds", "median"),
        )
        .reset_index()
    )
    record = {
        "scope": "paired training comparison, known onset, fixed settings",
        "dataset_revision": registry["dataset_revision"],
        "split_sha256": registry["split_sha256"],
        "registry_sha256": registry_digest,
        "configs_sha256": hashes,
        "forest_settings": settings,
        "statistical_protocol": protocol,
        "paired_scenario_bootstrap": intervals,
        "results": summary.to_dict(orient="records"),
    }
    (output / "summary.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    page = render_comparison(rows, summary, intervals, protocol)
    (output / "index.html").write_text(page, encoding="utf-8")
    print(summary.to_string(index=False))
    print(output / "index.html")


if __name__ == "__main__":
    main()
