"""Compare RE2 evidence combinations offline on the frozen training partition."""

import json
from dataclasses import asdict
from pathlib import Path

import pandas as pd
from prepare_re2_training_set import REGISTRY_PATH, prepare
from prepare_training_set import digest
from run_re2_training_audit import read_telemetry

from rootiq.evaluation.re2 import TRACE_ALIASES, matched_windows, metric_services
from rootiq.evaluation.re2_splits import SPLIT_PATH
from rootiq.evaluation.re2_training import TRAINING_MINUTES
from rootiq.ranking.fusion import (
    METHODS,
    SIGNALS,
    FusionConfig,
    log_evidence,
    metric_evidence,
    rank_evidence,
    service_evidence,
    trace_evidence,
)

ROOT = Path(__file__).resolve().parents[1]
ALIAS_METHOD = "available_alias"
INPUTS = (
    REGISTRY_PATH,
    SPLIT_PATH,
    "requirements-lock.txt",
    "scripts/prepare_re2_training_set.py",
    "scripts/prepare_training_set.py",
    "scripts/run_re2_training_audit.py",
    "scripts/run_re2_fusion.py",
    "src/rootiq/data/metrics.py",
    "src/rootiq/data/schema.py",
    "src/rootiq/data/traces.py",
    "src/rootiq/evaluation/re2.py",
    "src/rootiq/evaluation/re2_training.py",
    "src/rootiq/preprocessing/statistics.py",
    "src/rootiq/ranking/fusion.py",
)


def predict(metrics, logs, spans, onset, config):
    """Only the experiment harness sees the known injection time."""
    (_, m1, l1, t1), (_, m2, l2, t2) = matched_windows(
        metrics, logs, spans, onset, minutes=TRAINING_MINUTES
    )
    details = metric_evidence(m1, m2, metric_services(metrics), config)
    messages = log_evidence(l1, l2, config)
    evidence = service_evidence(details, messages, trace_evidence(t1, t2, config))
    rankings = [rank_evidence(evidence, method).assign(method=method) for method in METHODS]

    # Separate exploratory check. Recompute percentiles after mapping raw span names.
    mapped = [frame.assign(service=frame.service.replace(TRACE_ALIASES)) for frame in (t1, t2)]
    aliased = service_evidence(details, messages, trace_evidence(*mapped, config))
    rankings.append(rank_evidence(aliased, "available").assign(method=ALIAS_METHOD))
    return {
        "service_evidence": evidence.reset_index(),
        "alias_evidence": aliased.reset_index(),
        "metric_evidence": details,
        "rankings": pd.concat(rankings, ignore_index=True),
    }


def score_training(root, registry, config, *, predictor=predict, include_links=False):
    cases = registry["cases"]
    if registry["purpose"] != "re2_training_only" or any(c["partition"] != "train" for c in cases):
        raise ValueError("Fusion requires the verified RE2 training partition.")
    parts = {}
    for position, case in enumerate(cases, 1):
        identifier = case["incident_id"]
        onset = pd.Timestamp(case["inject_time"], unit="s", tz="UTC")
        telemetry = read_telemetry(
            root, identifier, registry["file_sha256"], include_links=include_links
        )
        for name, frame in predictor(*telemetry, onset, config).items():
            frame.insert(0, "incident_id", identifier)
            parts.setdefault(name, []).append(frame)
        if position % 10 == 0:
            print(f"Ranked {position}/{len(cases)} training incidents.", flush=True)
    return {name: pd.concat(frames, ignore_index=True) for name, frames in parts.items()}


def evaluate(rankings, cases, *, methods=(*METHODS, ALIAS_METHOD)):
    """Join labels after scoring. Include abstentions and unsupported roots in every denominator."""
    records = []
    groups = rankings.groupby(["incident_id", "method"]).indices
    for case in cases:
        identifier = case["incident_id"]
        root = case["root_cause_service"]
        for method in methods:
            result = rankings.iloc[groups.get((identifier, method), [])]
            positive = result.loc[result.score.gt(0)]
            leaders = positive.loc[positive.score.eq(positive.score.max())]
            ranks = positive.loc[positive.service.eq(root), "rank"]
            rank = int(ranks.iloc[0]) if len(ranks) else None
            records.append(
                {
                    "incident_id": identifier,
                    "method": method,
                    "root_service": root,
                    "fault": case["fault"],
                    "scenario_group": case["scenario_group"],
                    "top_candidates": " | ".join(leaders.service),
                    "leader_signals": int(leaders.available_signals.iloc[0])
                    if len(leaders) == 1
                    else None,
                    "top_tie": len(leaders) > 1,
                    "abstained": positive.empty,
                    "root_rank": rank,
                    "root_supported": rank is not None,
                    "top_1": rank == 1,
                    "top_3": rank is not None and rank <= 3,
                    "top_5": rank is not None and rank <= 5,
                    "rr": 1 / rank if rank else 0.0,
                }
            )
    results = pd.DataFrame(records).astype({"root_rank": "Int64", "leader_signals": "Int64"})
    base = results.loc[results.method.eq("metrics")].set_index("incident_id").rr
    results["rr_change"] = results.rr - results.incident_id.map(base)
    return results


def summarize(results, by):
    return (
        results.assign(better=results.rr_change.gt(0), worse=results.rr_change.lt(0))
        .groupby(by, sort=False, as_index=False)
        .agg(
            incidents=("incident_id", "size"),
            top_1=("top_1", "sum"),
            top_3=("top_3", "sum"),
            top_5=("top_5", "sum"),
            mrr=("rr", "mean"),
            abstained=("abstained", "sum"),
            top_ties=("top_tie", "sum"),
            better=("better", "sum"),
            worse=("worse", "sum"),
        )
    )


def run(root):
    config = FusionConfig()

    def hashes():
        return {Path(path).as_posix(): digest(root / path) for path in INPUTS}

    inputs = hashes()
    registry = prepare(root, verify_only=True)
    tables = score_training(root, registry, config)
    if hashes() != inputs:
        raise ValueError("RE2 fusion inputs changed during scoring.")
    results = evaluate(tables["rankings"], registry["cases"])
    tables["incident_results"] = results
    tables["scenario_results"] = summarize(results, ["root_service", "fault", "method"])
    tables["comparison"] = summarize(results, ["method"])
    evidence = tables["service_evidence"]
    fused = results.loc[results.method.eq("available")]
    solo = fused.leader_signals.eq(1).fillna(False)
    trace_frontend = solo & fused.top_candidates.eq("frontendservice")
    summary = {
        "scope": "RE2-OB training only, known injection time",
        "incidents": len(registry["cases"]),
        "scenarios": results.scenario_group.nunique(),
        "dataset_revision": registry["dataset_revision"],
        "minutes_each_side": TRAINING_MINUTES,
        "input_sha256": inputs,
        "config": asdict(config),
        "methods": {**METHODS, ALIAS_METHOD: SIGNALS},
        "exploratory_trace_aliases": {ALIAS_METHOD: TRACE_ALIASES},
        "service_incidents": len(evidence),
        "comparable_signals": evidence[list(SIGNALS)].count().to_dict(),
        "single_signal_leaders": int(solo.sum()),
        "single_signal_first_place_misses": int((solo & ~fused.top_1).sum()),
        "frontendservice_first_place_misses": int((trace_frontend & ~fused.top_1).sum()),
        "comparison": tables["comparison"].to_dict(orient="records"),
    }
    return summary, tables


def report(output, summary, tables):
    output.mkdir(parents=True, exist_ok=True)
    for name, frame in tables.items():
        frame.to_csv(output / f"{name}.csv", index=False)
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8"
    )
    comparison = tables["comparison"].set_index("method")
    metrics, fused, alias = [comparison.loc[m] for m in ("metrics", "available", ALIAS_METHOD)]
    n = summary["incidents"]
    results = tables["incident_results"]
    changes = results.loc[results.method.eq("available") & results.rr_change.ne(0)].copy()
    baseline = results.loc[results.method.eq("metrics")].set_index("incident_id")
    changes["metrics_rank"] = changes.incident_id.map(baseline.root_rank)
    changes = changes.rename(columns={"root_rank": "fusion_rank", "top_candidates": "fusion_lead"})

    def table(frame):
        display = frame.rename(columns=lambda name: name.replace("_", " ").capitalize())
        display = display.rename(columns={"Mrr": "MRR", "Incident id": "Incident ID"})
        html = display.to_html(index=False, border=0, na_rep="–", float_format="{:.3f}".format)
        return f'<div class="scroll">{html}</div>'

    main = comparison.drop(index=ALIAS_METHOD, columns="incidents").reset_index()
    main.method = main.method.str.replace("_", " + ").str.capitalize()
    fields = [
        "root_service",
        "fault",
        "metrics_rank",
        "fusion_rank",
        "fusion_lead",
        "leader_signals",
        "incident_id",
    ]
    coverage = summary["comparable_signals"]
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RootIQ · RE2 evidence fusion</title>
<style>
body{{font:16px/1.55 system-ui;color:#193748;max-width:1060px;margin:auto;padding:24px}}
h1,h2{{line-height:1.2}}h2{{margin-top:1.7em}}p{{max-width:86ch}}
header{{font-weight:650;color:#07675f;letter-spacing:.07em;font-size:.85rem}}
.cards{{display:flex;gap:12px;flex-wrap:wrap}}
.cards div{{flex:1 1 160px;padding:18px;background:#eef6f7;border-radius:8px}}
strong{{display:block;font-size:1.7em;font-variant-numeric:tabular-nums}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:.92rem}}
th,td{{text-align:right;padding:9px;border-bottom:1px solid #dbe6ec;white-space:nowrap}}
th:first-child,td:first-child{{text-align:left}}thead{{background:#edf5f7}}
tbody tr:hover{{background:#f6f8fa}}.scroll{{overflow:auto}}
a,summary{{color:#06666a}}summary{{cursor:pointer;padding:12px 0;font-weight:600}}
</style></head><body>
<header>ROOTIQ / RE2 ONLINE BOUTIQUE / TRAINING ONLY</header>
<h1>Which signals help locate the injected fault?</h1>
<p>Each method sees the same {n} incidents across {summary["scenarios"]} scenarios.
The evaluator supplies the injection time and compares {summary["minutes_each_side"]} minutes
on each side. Validation and test data remain reserved.</p>
<h2>How often the injected service ranked first</h2>
<div class="cards"><div>Metrics alone<strong>{int(metrics.top_1)} / {n}</strong></div>
<div>Fixed average<strong>{int(comparison.at["fixed", "top_1"])} / {n}</strong></div>
<div>Available signals<strong>{int(fused.top_1)} / {n}</strong></div></div>
<h2>Signal combinations</h2>
<p>Metrics measure shifts in typical readings. Logs measure changes in message volume
and recurring patterns. Traces measure increases in span duration and error rate.</p>
<p>Fixed divides the sum of observed scores by three. Available divides by the number
of usable signals for that service. Each pair also averages its available signals.
Better and worse count changes in the injected service’s rank relative to metrics alone.</p>
{table(main)}
<p>Only positive scores receive ranks. Ties take the last occupied place. Mean reciprocal
rank (MRR) gives zero credit to a missing or unsupported root, including abstentions.
Scores describe evidence strength and carry no probability interpretation.</p>
<h2>Where coverage affects the ranking</h2>
<p>Across {summary["service_incidents"]} service and incident pairs, {coverage["metrics"]}
had comparable metrics, {coverage["logs"]} had enough logs and {coverage["traces"]} had
enough spans. A missing signal has no vote. An observed signal with no change votes zero.</p>
<p>When averaging available signals, a service with only one signal ranked first
{summary["single_signal_leaders"]} times. It was the wrong service in
{summary["single_signal_first_place_misses"]} cases. The name <code>frontendservice</code>
accounted for {summary["frontendservice_first_place_misses"]} of those misses.</p>
<details><summary>Inspect the {len(changes)} changed rankings against metrics alone</summary>
{table(changes[fields])}</details>
<h2>Exploratory service name check</h2>
<p>Mapping trace spans from <code>frontendservice</code> to <code>frontend</code>
before aggregation produces {int(alias.top_1)} first-place hits,
{int(alias.top_3)} top-three hits and MRR {alias.mrr:.3f} with the available average.
This separate check assumes both names represent the same service.
All rows above keep the recorded names.</p>
<h2>Inspect the evidence</h2>
<p>Join on incident ID and service. A blank contribution means the signal was excluded
or lacked enough evidence. Contributions sum to the score for each supported candidate.</p>
<p><a href="rankings.csv">Blind rankings</a> ·
<a href="service_evidence.csv">Service evidence</a> ·
<a href="metric_evidence.csv">Metric evidence</a> ·
<a href="alias_evidence.csv">Alias check</a></p>
<p><a href="incident_results.csv">Incident results</a> ·
<a href="scenario_results.csv">Scenario results</a> ·
<a href="comparison.csv">All comparisons</a> ·
<a href="summary.json">Settings and provenance</a></p></body></html>"""
    (output / "index.html").write_text(page, encoding="utf-8")


def main():
    summary, tables = run(ROOT)
    output = ROOT / "reports/generated/re2_fusion"
    report(output, summary, tables)
    print(summary["scope"])
    print(tables["comparison"].to_string(index=False))
    print(output / "index.html")


if __name__ == "__main__":
    main()
