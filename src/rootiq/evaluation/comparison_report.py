"""Summaries of paired incident predictions and variation across training scenarios."""

import numpy as np
import pandas as pd


def paired_intervals(scenarios: pd.DataFrame) -> dict:
    """Resample whole, equally sized service/fault groups with both methods together."""
    if not scenarios.incidents.eq(5).all():
        raise ValueError("Expected five repetitions per method and scenario.")
    groups = scenarios.pivot(index="scenario_group", columns="method", values=["top1", "mrr"])
    if groups.isna().any().any() or set(groups.columns.levels[1]) != {
        "statistical",
        "isolation_forest",
    }:
        raise ValueError("Every scenario must include both methods.")
    seed, draws = 42, 5000
    indices = np.random.default_rng(seed).integers(len(groups), size=(draws, len(groups)))
    result = {
        "difference": "statistical minus isolation_forest",
        "groups": len(groups),
        "draws": draws,
        "seed": seed,
    }
    for metric in ["top1", "mrr"]:
        difference = groups[metric].statistical - groups[metric].isolation_forest
        samples = difference.to_numpy()[indices].mean(axis=1)
        result[metric] = {
            "estimate": float(difference.mean()),
            "percentile_95": np.quantile(samples, [0.025, 0.975]).tolist(),
        }
    return result


def render_comparison(rows, summary, intervals, protocol):
    methods = ["statistical", "isolation_forest"]
    names = ["Statistical", "Isolation Forest"]
    scores = summary.set_index("method").loc[methods]
    scores.index = names
    counts = scores.incidents.astype(str)
    overview = pd.DataFrame(
        {
            "Root ranked first": scores.root_first.astype(str) + " / " + counts,
            "Root in top three": scores.root_top3.astype(str) + " / " + counts,
            "Mean reciprocal rank": scores.mrr.map("{:.3f}".format),
            "Pre-injection checks with alerts": scores.checks_with_alerts.astype(str)
            + " / "
            + counts,
            "Pre-injection bins with alerts": scores.alerted_bins.astype(str)
            + " / "
            + scores.normal_bins.astype(str),
            "Abstentions": scores.abstentions,
            "Ties for first place": scores.tied_first,
            "Service coverage": scores.mean_candidate_coverage.map("{:.2%}".format),
            "Median processing time": scores.median_processing_seconds.map("{:.3f} s".format),
        }
    ).T
    by_fault = rows.groupby(["fault", "method"]).hit_at_1.sum().unstack()[methods]
    by_fault.columns = names
    by_fault.index = by_fault.index.map(
        {
            "cpu": "CPU",
            "mem": "Memory",
            "loss": "Packet loss",
            "delay": "Delay",
            "disk": "Disk",
        }
    )
    by_fault.index.name = "Fault"
    lower, upper = intervals["top1"]["percentile_95"]
    difference = intervals["top1"]["estimate"]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RootIQ training comparison</title>
<style>
body {{font:16px/1.55 system-ui;color:#20394b;max-width:860px;margin:auto;padding:20px}}
h1,h2 {{line-height:1.2}} h2 {{margin-top:1.5em}} a {{color:#086878}}
table {{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}
td,th {{text-align:right;padding:.55rem;border-bottom:1px solid #dde6e8}}
th:first-child {{text-align:left}} thead {{background:#edf5f7}}
tbody th {{font-weight:500}} .scroll {{overflow-x:auto}}
</style></head><body>
<h1>RootIQ training comparison</h1>
<p>Both methods ranked services in {rows.incident_id.nunique()} Online Boutique incidents
across {intervals["groups"]} training scenarios. The experiment supplied the injection time.
Validation and test scenarios are reserved for later evaluation.</p>
<div class="scroll">{overview.to_html(border=0)}</div>
<p>A rank of one earns one point, a rank of two earns half a point, and so on.
Roots with zero evidence earn zero. Ties use alphabetical service order.</p>
<h2>First-place diagnoses by fault</h2>
<p>Each category includes 15 incidents across three service and fault combinations.</p>
<div class="scroll">{by_fault.to_html(border=0)}</div>
<p>The difference in first-place rates (statistical minus Isolation Forest) was
{100 * difference:+.1f} percentage points. Resampling whole scenarios in pairs gave a
95% bootstrap interval of {100 * lower:+.1f} to {100 * upper:+.1f} points.
This describes variation across the observed training scenarios.</p>
<h2>How to read the alert counts</h2>
<p>Each method fitted {protocol["reference_minutes"]} minutes of past measurements,
then scored a separate {protocol["normal_check_minutes"]}-minute pre-injection check and
a {protocol["post_minutes"]}-minute diagnosis. Each check counts once if any service
alerts. The bin count shows how long alerts persisted. Adjacent bins are dependent.</p>
<p>Coverage measures the fraction of service bins with usable evidence. Both times include
window preparation, fitting, binning, scoring and ranking. File reads, integrity checks
and report generation fall outside these timings.</p>
<p><a href="scenario_results.csv">Scenario results</a> ·
<a href="incident_results.csv">Incident results</a> ·
<a href="predictions.jsonl">Blind predictions</a> ·
<a href="summary.json">Run settings and provenance</a></p>
</body></html>"""
