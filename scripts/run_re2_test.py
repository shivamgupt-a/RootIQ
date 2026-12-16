"""Run the frozen, metrics-only RE2 test and publish blind predictions before evaluation."""

import argparse
from pathlib import Path

import pandas as pd
from freeze_re2_test import PLAN_PATH, PROTOCOL_PATH, evaluate_test
from prepare_re2_test_set import (
    PREDICTIONS_PATH,
    REGISTRY_PATH,
    RESULTS_PATH,
    prepare,
)
from prepare_re2_validation_set import require_record
from prepare_training_set import digest, read_json

from rootiq.data import load_metrics
from rootiq.detection.statistical import json_safe_records
from rootiq.evaluation.re2 import metric_services
from rootiq.evaluation.re2_test import check_batch, predict_metrics
from rootiq.evaluation.splits import canonical_json

ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = Path("reports/generated/re2_test")


def score_blind(root, schedule, hashes):
    """The scorer receives only opaque IDs, known onsets and blind file checksums."""
    parts, inventory = {}, {}
    for identifier, injection in schedule:
        relative = Path("data/blind") / identifier / "metrics.parquet"
        metrics = load_metrics(root / relative)
        if digest(root / relative) != hashes[relative.as_posix()]:
            raise ValueError("Blind test metrics changed while reading.")
        inventory[identifier] = set(metric_services(metrics).values())
        onset = pd.Timestamp(injection, unit="s", tz="UTC")
        for name, frame in predict_metrics(metrics, onset).items():
            frame.insert(0, "incident_id", identifier)
            parts.setdefault(name, []).append(frame)
    tables = {name: pd.concat(frames, ignore_index=True) for name, frames in parts.items()}
    check_batch(tables["rankings"], inventory)
    return tables, inventory


def run(root, *, verify_only=False):
    predictions, results = root / PREDICTIONS_PATH, root / RESULTS_PATH
    if (verify_only or results.exists()) and not predictions.is_file():
        raise FileNotFoundError("Missing saved RE2 test predictions.")
    if verify_only and not results.is_file():
        raise FileNotFoundError("Missing saved RE2 test results.")
    plan, registry = prepare(root, verify_only=True)
    provenance = {
        "schema_version": 1,
        "purpose": plan["purpose"],
        "method": plan["primary"],
        "dataset_revision": plan["dataset_revision"],
        "split_sha256": plan["split_sha256"],
        "protocol_sha256": plan["protocol_sha256"],
        "plan_sha256": registry["plan_sha256"],
        "registry_sha256": digest(root / REGISTRY_PATH),
    }
    cases = registry["cases"]
    schedule = [(case["incident_id"], case["inject_time"]) for case in cases]
    hashes = {k: v for k, v in registry["file_sha256"].items() if k.startswith("data/blind/")}
    tables, inventory = score_blind(root, schedule, hashes)
    require_record(root / PLAN_PATH, plan, create=False)
    require_record(root / REGISTRY_PATH, registry, create=False)
    if digest(root / PROTOCOL_PATH) != plan["protocol_sha256"]:
        raise ValueError("Test protocol changed during scoring.")

    batch = {**provenance, "rankings": json_safe_records(tables["rankings"])}
    require_record(predictions, batch, create=not verify_only and not results.exists())
    saved = read_json(predictions)
    if saved != batch:
        raise ValueError("Saved test predictions changed while reading.")
    # The only label join uses the complete batch read back from disk.
    rankings = pd.DataFrame(saved["rankings"])
    rankings["score"] = rankings.score.astype(float)
    tables.update(evaluate_test(plan, cases, rankings, inventory))
    summary = {
        **provenance,
        "predictions_sha256": digest(predictions),
        "ranking_rows": len(rankings),
        "overall": json_safe_records(tables["overall"])[0],
        "scenario_results": json_safe_records(tables["scenario_results"]),
        "incident_results": json_safe_records(tables["incident_results"]),
    }
    require_record(predictions, batch, create=False)
    require_record(results, summary, create=not verify_only)
    return summary, tables


def miss_evidence(tables):
    """Show the strongest metric for the injected service and each tied leader."""
    results = tables["incident_results"]
    evidence = tables["service_evidence"].set_index(["incident_id", "service"])
    rankings = tables["rankings"]
    rows = []
    columns = ["incident_id", "fault", "role", "service", "rank", "strongest_metric", "score"]
    for case in results.loc[~results.top_1].itertuples():
        group = rankings.loc[rankings.incident_id.eq(case.incident_id)].set_index("service")
        leaders = group.loc[group.score.gt(0) & group.score.eq(group.score.max())]
        for service in dict.fromkeys([case.root_service, *leaders.index]):
            role = "Injected" if service == case.root_service else "Leader"
            if service == case.root_service and service in leaders.index:
                role = "Injected, tied"
            key = (case.incident_id, service)
            rows.append(
                [
                    case.incident_id,
                    case.fault,
                    role,
                    service,
                    group.at[service, "rank"] if service in group.index else None,
                    evidence.at[key, "strongest_metric"] if key in evidence.index else None,
                    group.at[service, "score"] if service in group.index else None,
                ]
            )
    return pd.DataFrame(rows, columns=columns)


def closest_rankings(tables):
    """Compare the two highest positive scores for inspection only."""
    rankings = tables["rankings"]
    scores = rankings.loc[rankings.score.gt(0)].merge(
        tables["service_evidence"][["incident_id", "service", "strongest_metric"]],
        on=["incident_id", "service"],
        validate="one_to_one",
    )
    rows = []
    for identifier, group in scores.groupby("incident_id", sort=False):
        if len(group) < 2:
            continue
        first, second = group.nlargest(2, "score").itertuples(index=False)
        rows.append(
            [
                identifier,
                first.strongest_metric,
                first.score,
                second.strongest_metric,
                second.score,
                first.score - second.score,
            ]
        )
    return pd.DataFrame(
        rows,
        columns=[
            "incident_id",
            "first_metric",
            "first_score",
            "second_metric",
            "second_score",
            "gap",
        ],
    ).sort_values("gap", kind="stable")


def report(output, summary, tables):
    output.mkdir(parents=True, exist_ok=True)
    misses = miss_evidence(tables)
    closest = closest_rankings(tables)
    exports = {**tables, "miss_evidence": misses, "score_gaps": closest}
    for name, frame in exports.items():
        frame.to_csv(output / f"{name}.csv", index=False)
    (output / "summary.json").write_bytes(canonical_json(summary).encode())

    def table(frame):
        frame = frame.copy()
        frame.columns = [
            name.replace("_", " ").capitalize().replace("Mrr", "MRR") for name in frame
        ]
        content = frame.to_html(index=False, border=0, na_rep="–", float_format="{:.4f}".format)
        return f'<div class="scroll">{content}</div>'

    overall = summary["overall"]
    n = overall["incidents"]
    scenarios = tables["scenario_results"].copy()
    scenarios["scenario_group"] = scenarios.scenario_group.str.replace(
        "RE2-OB|", "", regex=False
    ).str.replace("|", " / ", regex=False)
    incidents = tables["incident_results"][
        ["incident_id", "root_service", "fault", "top_candidates", "root_rank", "rr"]
    ]
    review = table(misses) if len(misses) else "<p>All injected services ranked first.</p>"
    gaps = table(closest.head(3)) if len(closest) else ""
    links = " &middot; ".join(
        f'<a href="{name}.csv">{name.replace("_", " ").capitalize()}</a>' for name in exports
    )
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RootIQ · RE2 final test</title>
<style>
body{{font:16px/1.55 system-ui;color:#193748;max-width:1120px;margin:auto;padding:24px}}
header,a,summary{{color:#086766}}header,summary{{font-weight:650}}summary{{cursor:pointer}}
h1,h2{{line-height:1.2}}p{{max-width:88ch}}.scroll{{overflow:auto;margin-bottom:24px}}
aside{{padding:16px;border-left:4px solid #086766;background:#edf5f7}}
table{{width:100%;border-collapse:collapse;font-size:.9rem;font-variant-numeric:tabular-nums}}
td,th{{white-space:nowrap;text-align:right;padding:9px;border-bottom:1px solid #dae6ea}}
thead,tr:hover{{background:#edf5f7}}td:first-child,th:first-child{{text-align:left}}
</style></head><body><header>ROOTIQ / RE2 ONLINE BOUTIQUE / FINAL TEST</header>
<h1>{overall["top_1"]} of {n} injected services ranked first</h1>
<aside><strong>{overall["top_1"] / n:.1%} Top-1 accuracy</strong> across {len(scenarios)}
held-out scenarios. Metrics alone was both the selected method and the baseline.
Each recording contributes once.</aside>
<h2>Overall results</h2>{table(tables["overall"])}
<p>Top columns count hits. Ties take the last occupied rank. Mean reciprocal rank
(MRR) gives zero credit to unranked or absent injected services. Abstentions remain
in the denominator.</p>
<h2>Service and fault scenarios</h2>{table(scenarios)}
<p>Each scenario has three repetitions that may be related. The scorer used 180 seconds
on either side of a known injection. These results measure retrospective service
localization. They do not measure fault classification or live alerting.</p>
<h2>First-place misses</h2>{review}
<h2>Closest rankings</h2>
<p>{len(closest)} incidents had at least two positive scores. The smallest gaps below
compare the strongest metric for each of the two leading services. These differences
are descriptive only. Scores are uncalibrated and do not measure confidence.</p>{gaps}
<details><summary>Inspect all {n} incidents</summary>{table(incidents)}</details>
<h2>Evidence and reproducibility</h2>
<p>Predictions were saved before the label join.
The ranking table contains {summary["ranking_rows"]} incident and service pairs.</p>
<p>{links} &middot; <a href="summary.json">Results and input hashes</a></p>
</body></html>"""
    (output / "index.html").write_text(page, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true", help="Check existing records offline")
    args = parser.parse_args()
    summary, tables = run(ROOT, verify_only=args.verify_only)
    if not args.verify_only:
        report(ROOT / REPORT_PATH, summary, tables)
        print(ROOT / REPORT_PATH / "index.html")
    print("RE2 final test, known injection time")
    print(tables["overall"].to_string(index=False))
    print(tables["scenario_results"].to_string(index=False))


if __name__ == "__main__":
    main()
