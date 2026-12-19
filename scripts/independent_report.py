"""Render verified results locally. Presentation is separate from the frozen experiment."""

from html import escape

import pandas as pd

from rootiq.diagnosis_report import STYLE
from rootiq.evaluation.splits import canonical_json


def table(rows, fields):
    frame = pd.DataFrame(rows)[list(fields)].rename(columns=fields)
    html = frame.to_html(index=False, border=0, na_rep="—", float_format=lambda x: f"{x:.2f}")
    return f'<div class="scroll">{html}</div>'


def render(report):
    base, grouped = report["overall"]
    changes = report["changes"]
    passed = report["grouping_passed"]
    verdict = "Grouping passed the comparison" if passed else "Keep the current policy"
    n = base["incidents"]
    fields = {
        "policy": "Policy",
        "alerts": "Sent",
        "early_alerts": "Early",
        "early_per_hour": "Early / h",
        "matched": "Matched",
        "missed": "Missed",
        "median_alert_s": "Alert (s)",
        "max_alert_s": "Max (s)",
        "median_diagnosis_s": "Diagnosis (s)",
        "root_triggered": "Root triggered",
        "root_first": "Top 1",
    }
    scenarios = sorted(report["scenarios"], key=lambda r: (r["service"], r["fault"], r["policy"]))
    summary = table(report["overall"], fields)
    breakdown = table(scenarios, {"service": "Service", "fault": "Fault", **fields})
    details = table(
        report["incidents"],
        {
            "recording": "Run",
            "policy": "Policy",
            "service": "Injected service",
            "fault": "Fault",
            "repetition": "Repeat",
            "early_alerts": "Early",
            "matched_alert": "Match",
            "alert_delay_s": "Alert (s)",
            "diagnosis_delay_s": "Diagnosis (s)",
            "matched_outcome": "Outcome",
            "root_rank": "Root rank",
            "excluded_columns": "Excluded",
        },
    )
    outcomes = table(
        report["overall"],
        {
            "policy": "Policy",
            "grouped": "Withheld",
            "straddling_alerts": "Across onset",
            "pending": "Pending",
            "abstained": "Abstained",
            "matched_pending": "Pending matches",
            "matched_abstained": "Abstained matches",
            "eligible_s": "Eligible seconds",
        },
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RootIQ · Independent replay</title><style>{STYLE}
.stats strong{{font-size:26px}}.lead{{margin-top:22px}}
summary{{cursor:pointer;color:#005d54;font-weight:650}}details{{margin-top:18px}}
code{{overflow-wrap:anywhere}}</style>
<header><nav><strong>Root<span>IQ</span></strong>Independent replay · v1</nav></header>
<main><div class="eyebrow">RE3 · Online Boutique · Code-level faults</div>
<h1>{verdict}</h1>
<p>Grouping must reduce early notifications without losing or delaying a match or
losing a first-place diagnosis on any recording. Both policies use the same detector.</p>
<article class="lead"><div class="eyebrow">Effect of ten-minute grouping</div>
<div class="stats">
<div><strong>{changes["early_saved"]}</strong>Early alerts saved</div>
<div><strong>{changes["lost"]}</strong>Matches lost</div>
<div><strong>{changes["delayed"]}</strong>Matches delayed</div>
<div><strong>{changes["lost_first"]}</strong>First places lost</div></div>
<p>{base["alerts"]} notifications became {grouped["alerts"]}.
Early notifications went from {base["early_alerts"]} to {grouped["early_alerts"]}.</p>
</article>
<h2>Detection and diagnosis across {n} recordings</h2>
<p>First qualifying alert within 180 seconds of injection, using only post-injection
support. Delay columns show medians for available matches and the maximum alert delay.
Top 1 counts the injected service ranked first across all {n} recordings.</p>{summary}
<p>Root triggered counts matches with an initial signal from the injected service.
Ranking uses a longer window. A temporal match alone cannot establish causation.</p>
<h2>Coverage and unresolved notifications</h2>{outcomes}
<p>Early rates pool eligible five-second checks through injection. The data do not
label all earlier deviations. Pending and abstained counts cover all sent alerts.</p>
<h2>Scenario results</h2><p>Each service and fault combination has three repetitions.</p>
{breakdown}<details><summary>Inspect matched alerts and misses by recording</summary>
{details}</details>
<footer>Metrics only. New fault scenarios in the same application. No deployment change.
<br>Blind batch SHA-256 <code>{escape(report["events_sha256"])}</code></footer></main></html>"""


def publish(folder, report, *, verify_only):
    files = {"index.html": render(report), "summary.json": canonical_json(report)}
    for key in ("overall", "scenarios", "incidents", "pairs"):
        files[key + ".csv"] = pd.DataFrame(report[key]).to_csv(index=False, lineterminator="\n")
    if not verify_only:
        folder.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = folder / name
        if not verify_only and not path.exists():
            with path.open("xb") as out:
                out.write(content.encode())
        if path.read_bytes() != content.encode():
            raise ValueError(f"{name} differs from the independent evaluation.")
