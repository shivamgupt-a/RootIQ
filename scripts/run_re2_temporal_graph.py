"""Compare trace-backed temporal rankings on the verified RE2-OB training cohort."""

import json
from dataclasses import asdict
from pathlib import Path

import pandas as pd
from prepare_re2_training_set import prepare
from prepare_training_set import digest
from run_re2_fusion import INPUTS as FUSION_INPUTS
from run_re2_fusion import evaluate, score_training, summarize

from rootiq.evaluation.re2 import matched_windows, metric_services
from rootiq.evaluation.re2_training import TRAINING_MINUTES
from rootiq.ranking.fusion import (
    log_evidence,
    metric_evidence,
    rank_evidence,
    service_evidence,
    trace_evidence,
)
from rootiq.ranking.temporal import (
    GRAPH_METHODS,
    TemporalConfig,
    call_samples,
    edge_evidence,
    metric_confirmations,
    rank_temporal,
)

ROOT = Path(__file__).resolve().parents[1]
INPUTS = (*FUSION_INPUTS, "scripts/run_re2_temporal_graph.py", "src/rootiq/ranking/temporal.py")
BASELINES = ("metrics", "metrics_logs", "available")
METHODS = (*BASELINES, *GRAPH_METHODS)


def predict(metrics, logs, spans, onset, config):
    """Restrict both sides of each span join to the same observation period."""
    (_, m1, l1, t1), (_, m2, l2, t2) = matched_windows(
        metrics, logs, spans, onset, minutes=TRAINING_MINUTES
    )
    details = metric_evidence(m1, m2, metric_services(metrics), config.fusion)
    evidence = service_evidence(
        details, log_evidence(l1, l2, config.fusion), trace_evidence(t1, t2, config.fusion)
    )
    past, active = call_samples(t1), call_samples(t2)
    active["observed_at"] = active.observed_at - onset
    relative = m2.set_axis(m2.index - onset)
    evidence["metric_confirmed_s"] = metric_confirmations(relative, details, evidence, config)
    edges = edge_evidence(past, active, evidence, config, seconds=TRAINING_MINUTES * 60)
    rankings = [rank_evidence(evidence, name).assign(method=name) for name in BASELINES]
    rankings.append(rank_temporal(evidence, edges, config))
    return {
        "service_evidence": evidence.reset_index(),
        "metric_evidence": details,
        "edge_evidence": edges,
        "rankings": pd.concat(rankings, ignore_index=True),
    }


def paired_changes(results):
    """Compare the same incident under each successive change to the ranking rule."""
    scores = results.pivot(index="incident_id", columns="method", values="rr")
    rows = []
    for method, baseline in (
        ("local", "metrics"),
        ("graph", "local"),
        ("temporal_graph", "local"),
        ("temporal_graph", "graph"),
        ("graph_no_logs", "metrics"),
        ("temporal_no_logs", "metrics"),
        ("temporal_no_logs", "graph_no_logs"),
    ):
        difference = scores[method] - scores[baseline]
        rows.append(
            {
                "method": method,
                "baseline": baseline,
                "improved": int(difference.gt(0).sum()),
                "unchanged": int(difference.eq(0).sum()),
                "worsened": int(difference.lt(0).sum()),
                "mrr_change": float(difference.mean()),
            }
        )
    return pd.DataFrame(rows)


def run(root):
    config = TemporalConfig()

    def hashes():
        return {Path(path).as_posix(): digest(root / path) for path in INPUTS}

    inputs = hashes()
    registry = prepare(root, verify_only=True)
    tables = score_training(root, registry, config, predictor=predict, include_links=True)
    if inputs != hashes():
        raise ValueError("Temporal ranking inputs changed during scoring.")
    rankings = tables["rankings"]
    keys = ["incident_id", "service", "method"]
    expected = tables["service_evidence"].set_index(keys[:2]).index
    counts = rankings.groupby(keys[:2]).size()
    if (
        set(rankings.method) != set(METHODS)
        or rankings.duplicated(keys).any()
        or not counts.index.equals(expected.sort_values())
        or not counts.eq(len(METHODS)).all()
    ):
        raise ValueError("Expected one ranking per method for every observed service.")
    results = evaluate(rankings, registry["cases"], methods=METHODS)
    tables["incident_results"] = results
    tables["scenario_results"] = summarize(results, ["root_service", "fault", "method"])
    tables["comparison"] = summarize(results, ["method"])
    tables["paired_changes"] = paired_changes(results)
    edges = tables["edge_evidence"]
    tables["edge_summary"] = edges.groupby(["caller", "callee"], as_index=False).agg(
        incidents=("incident_id", "size"),
        comparable=("slowdown", "count"),
        graph_support=("graph_support", lambda s: s.gt(0).sum()),
        temporal_support=("temporal_support", lambda s: s.gt(0).sum()),
    )
    summary = {
        "scope": "RE2-OB training only, known injection time",
        "incidents": len(registry["cases"]),
        "scenarios": results.scenario_group.nunique(),
        "dataset_revision": registry["dataset_revision"],
        "minutes_each_side": TRAINING_MINUTES,
        "config": asdict(config),
        "methods": METHODS,
        "exploratory_methods": ["graph_no_logs", "temporal_no_logs"],
        "input_sha256": inputs,
        "edge_checks": len(edges),
        "edge_status": edges.status.value_counts().to_dict(),
        "incidents_with_temporal_support": edges.loc[
            edges.temporal_support.gt(0), "incident_id"
        ].nunique(),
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
    edges = tables["edge_evidence"]
    supported = edges.loc[edges.temporal_support.gt(0)]
    config = summary["config"]
    methods = {
        "metrics": "Metrics",
        "metrics_logs": "Metrics + logs, average",
        "available": "All available signals, average",
        "local": "Metrics + log support",
        "graph": "Graph",
        "temporal_graph": "Temporal graph",
        "graph_no_logs": "Graph without logs",
        "temporal_no_logs": "Temporal graph without logs",
    }

    def table(frame):
        frame = frame.copy()
        for field in ("method", "baseline"):
            if field in frame:
                frame[field] = frame[field].map(methods)
        frame.columns = [
            name.replace("_", " ")
            .capitalize()
            .replace("Mrr", "MRR")
            .replace("Incident id", "Incident ID")
            for name in frame
        ]
        html = frame.to_html(index=False, border=0, na_rep="–", float_format="{:.3f}".format)
        return f'<div class="scroll">{html}</div>'

    rows = comparison.reset_index()[["method", "top_1", "top_3", "top_5", "mrr", "abstained"]]
    checks = edges.status.str.replace("_", " ").value_counts().reset_index(name="checks")
    links = " · ".join(
        f'<a href="{name}.csv">{name.replace("_", " ").capitalize()}</a>' for name in tables
    )
    timing = [
        "caller",
        "callee",
        "callee_confirmed_s",
        "caller_confirmed_s",
        "lag_s",
        "temporal_support",
        "incident_id",
    ]
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RootIQ · Temporal graph study</title>
<style>
body{{font:16px/1.55 system-ui;max-width:1040px;margin:auto;padding:24px;color:#193748}}
header,a,summary{{color:#086766}}header,summary{{font-weight:650}}
h1,h2{{line-height:1.2}}h2{{margin-top:1.6em}}p{{max-width:88ch}}
.scroll{{overflow:auto}}table{{width:100%;border-collapse:collapse;font-size:.92rem}}
td,th{{padding:9px;white-space:nowrap;text-align:right;border-bottom:1px solid #dce6eb}}
th:first-child,td:first-child{{text-align:left}}thead,aside{{background:#edf5f7}}
tr:hover{{background:#f6f9fa}}td{{font-variant-numeric:tabular-nums}}
aside{{padding:16px;border-left:4px solid #086766}}summary{{cursor:pointer;padding:10px 0}}
</style></head><body><header>ROOTIQ / RE2 ONLINE BOUTIQUE / TRAINING ONLY</header>
<h1>Does the order of symptoms help locate the fault?</h1>
<p>{summary["incidents"]} incidents from {summary["scenarios"]} scenarios. Each observation
covers {summary["minutes_each_side"]} minutes on either side of a known injection.
Validation and test incidents remain reserved.</p>
<aside>First place went to the injected service in
<b>{comparison.at["metrics", "top_1"]}</b> incidents using metrics alone,
<b>{comparison.at["graph", "top_1"]}</b> using observed calls and
<b>{comparison.at["temporal_graph", "top_1"]}</b> when also requiring the callee to change first.
</aside>
<h2>Ranking results</h2>
<p>The first three methods reproduce earlier comparisons. Next, logs can add support
to an existing metric change. The two graph methods build on that score.
The final two rows are exploratory checks that remove log support.</p>
{table(rows)}
<p>Top columns count hits. Mean reciprocal rank (MRR) gives no credit for a missing or
unsupported root. Tied scores take the last occupied rank. Scores are uncalibrated.</p>
<details><summary>How often each rule improved or worsened the injected service’s rank</summary>
{table(tables["paired_changes"])}</details>
<h2>Timing on observed calls</h2>
<p>Each row counts incidents with the same recorded caller and callee. A comparable pair
has at least {config["fusion"]["min_events"]} distinct parent spans in each window.
Graph support requires a confirmed callee metric shift and slower parent spans.
Temporal support additionally requires the caller to confirm later, within
{config["max_lag_seconds"]} seconds.</p>
{table(tables["edge_summary"])}
<p>Of {summary["edge_checks"]} checks, {len(supported)} met the timing rule.
They came from {summary["incidents_with_temporal_support"]} incidents.
The study uses each full window to select the strongest metric and the direction of its
change. Confirmation times describe the recorded incident retrospectively.
Measurements can have different reporting delays. Their order alone cannot establish
which service caused the fault.</p>
<details><summary>Inspect confirmation times in seconds after injection</summary>
{table(supported[timing])}</details>
<details><summary>See why calls qualified or were excluded</summary>{table(checks)}</details>
<h2>Evidence and reproducibility</h2>
<p>Match incident ID and service across the ranking and evidence tables. For each
supporting caller, look up the row where the candidate is the callee.</p>
<p>{links} · <a href="summary.json">Settings and input hashes</a></p></body></html>"""
    (output / "index.html").write_text(page, encoding="utf-8")


def main():
    summary, tables = run(ROOT)
    output = ROOT / "reports/generated/re2_temporal_graph"
    report(output, summary, tables)
    print(summary["scope"])
    print(tables["comparison"].to_string(index=False))
    print(tables["paired_changes"].to_string(index=False))
    print(output / "index.html")


if __name__ == "__main__":
    main()
