"""Offline diagnosis pages. All incident text is escaped and all links are local."""

import re
from html import escape

from rootiq.evaluation.splits import canonical_json

STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f5f7fa;color:#172e44;font:16px/1.55 system-ui,sans-serif}
header{background:#102c41;color:white}
nav,main{max-width:1160px;margin:auto;padding:0 28px}
nav{display:flex;align-items:center;gap:20px;min-height:64px;flex-wrap:wrap;padding-block:12px}
nav a{color:#e5f6fd}nav strong{font-size:21px;margin-right:auto;letter-spacing:-.5px}
nav strong span{color:#6fe2cb}
main{padding-block:34px 64px}
a{color:#01675e;text-underline-offset:3px}
a:hover{color:#21897f}
:focus-visible{outline:3px solid #c2760e;outline-offset:4px}
h1,h2,h3{line-height:1.2;margin:0;overflow-wrap:anywhere}
h1{font-size:clamp(26px,4vw,38px);letter-spacing:-1.2px;margin:5px 0 12px}
h2{margin:32px 0 14px;font-size:22px}
h3{font-size:17px}
p{margin:8px 0;max-width:86ch}
small,.note{color:#50667b;font-size:14px;overflow-wrap:anywhere}
.eyebrow{color:#006a5f;letter-spacing:1.4px;font-weight:700;font-size:12px;text-transform:uppercase}
article,.scroll{border:1px solid #d9e3eb;border-radius:12px;background:white}
article{padding:22px}
.lead{border-top:4px solid #148375}
.flex{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr));gap:14px}
.stats{display:flex;gap:26px;margin:14px 0 4px;flex-wrap:wrap}
.stats strong{display:block;font-size:19px;font-variant-numeric:tabular-nums}
.ref{font:600 13px ui-monospace,monospace;color:#005d54;background:#e2f5f0;padding:3px 6px;
border-radius:5px;white-space:nowrap;text-decoration:none}
svg{display:block;width:100%;margin-top:16px}
li+li{margin-top:12px}ol{margin:0;padding-left:23px}
.scroll{overflow:auto;max-height:640px;margin-top:14px}
table{border-collapse:collapse;width:100%;white-space:nowrap;font-size:14px;
font-variant-numeric:tabular-nums}
td,th{text-align:right;padding:11px 13px;border-bottom:1px solid #e5ecf1}
th{position:sticky;top:0;background:#eaf0f5;color:#41566b;z-index:1}
td:first-child,th:first-child,td:nth-child(2),th:nth-child(2){text-align:left}
tr:hover{background:#f0faf8}tr:target{background:#fff1bf}tr{scroll-margin-top:60px}
td strong{color:#075c56}
footer{margin-top:28px;color:#455c73;border-top:1px solid #d7e4ea;padding-top:16px}
@media(max-width:600px){nav,main{padding-inline:14px}article{padding:16px}nav{gap:12px}
.stats{gap:16px}nav strong{width:100%}}
@media print{.scroll{max-height:none;overflow:visible}td,th{padding:3px;font-size:9px}
article,tr{break-inside:avoid}nav a{display:none}th{position:static}}
"""


def _page(title, nav, body):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · RootIQ</title><style>{STYLE}</style></head>
<body><header><nav><strong>Root<span>IQ</span></strong>{nav}</nav></header>
<main>{body}</main></body></html>"""


def _number(value):
    return "—" if value is None else f"{value:.6g}"


def _refs(ids):
    return " ".join(f'<a class="ref" href="#{ref}">{ref}</a>' for ref in ids)


def _table(columns, rows):
    headings = "".join(f"<th scope='col'>{column}</th>" for column in columns)
    return (
        f'<div class="scroll"><table><thead><tr>{headings}</tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def _title(report):
    return " / ".join(report["leaders"]) or "No qualifying shift"


def _chart(row, report):
    """Bars share one scale within a metric. Missing bins are marked by a cross."""
    values = row["trend"]
    observed = [v for v in values if v is not None]
    lo, hi = min([0, *observed]), max([0, *observed])

    def y(value):
        return 100 - 90 * (value - lo) / (hi - lo) if hi > lo else 100

    width = 432 / len(values)
    bars = []
    for i, value in enumerate(values):
        x = 4 + i * width
        if value is None:
            bars.append(f'<path d="M{x + 2} 93l6 6m-6 0l6 -6" stroke="#b85d00"/>')
            continue
        color = "#677e99" if i < len(values) / 2 else "#088373"
        top = min(y(0), y(value))
        height = abs(y(0) - y(value))
        bars.append(
            f'<rect x="{x:g}" y="{top:g}" width="{width - 2:g}" height="{height:g}" '
            f'fill="{color}"><title>{_number(value)}</title></rect>'
        )
    seconds = report["window_seconds"]
    return f"""<svg viewBox="0 0 440 128" role="img" aria-label="Median trend around onset">
<rect width="440" height="103" fill="#f4f7fa" rx="4"/>
<path d="M4 {y(0):g} H436" stroke="#9ab0c1"/>{"".join(bars)}
<path d="M219 3V106" stroke="#142e43" stroke-dasharray="3 3"/>
<g font-family="system-ui" font-size="12" fill="#425970">
<text x="4" y="121">−{seconds} s</text><text x="219" y="121" text-anchor="middle">Onset</text>
<text x="436" y="121" text-anchor="end">+{seconds} s</text></g></svg>
<small>Vertical scale from {_number(lo)} to {_number(hi)} in recorded units</small>"""


def _signal(row, report):
    return f"""<article>
<div class="flex"><h3>{escape(row["metric"])}</h3>{_refs([row["id"]])}</div>
<div class="stats">
<div><small>Before median</small><strong>{_number(row["before_median"])}</strong></div>
<div><small>After median</small><strong>{_number(row["after_median"])}</strong></div>
<div><small>Score</small><strong>{_number(row["metric_score"])}</strong></div>
</div>{_chart(row, report)}
<p class="note">Absolute shift <b>{_number(abs(row["change"]))}</b> ·
Threshold <b>{_number(row["threshold"])}</b></p>
</article>"""


def _services(report, lookup):
    rows = []
    for service in report["services"]:
        ref = service["evidence_id"]
        if ref:
            signal = escape(lookup[ref]["metric"])
        elif service["status"] == "within_threshold":
            signal = "Within threshold"
        else:
            signal = "Insufficient samples"
        rows.append(f"""<tr><td>{_number(service["rank"])}</td>
<td><strong>{escape(service["service"])}</strong></td>
<td>{_number(service["score"])}</td><td>{signal}</td>
<td>{_refs([ref]) if ref else "—"}</td></tr>""")
    return _table(["Rank", "Service", "Score", "Strongest change", "Source"], rows)


def _evidence(report):
    rows = []
    for row in report["evidence"]:
        rows.append(f"""<tr id="{row["id"]}"><td>{row["id"]}</td>
<td>{escape(row["metric"])}</td><td>{_number(row["before_median"])}</td>
<td>{_number(row["after_median"])}</td><td>{_number(row["change"])}</td>
<td>{_number(row["threshold"])}</td><td>{_number(row["metric_score"])}</td>
<td>{row["before_samples"]} / {row["after_samples"]}</td>
<td>{escape(row["scale_policy"])}</td><td>{_number(row["reference_scale"])}</td></tr>""")
    return _table(
        [
            "ID",
            "Metric",
            "Before",
            "After",
            "Change",
            "Threshold",
            "Score",
            "Samples B / A",
            "Scale rule",
            "Scale",
        ],
        rows,
    )


def _incident(report, previous, following):
    identifier = report["incident_id"]
    lookup = {row["id"]: row for row in report["evidence"]}
    checks = "".join(
        f"<li>{escape(item['check'])} {_refs(item['references'])}</li>"
        for item in report["next_checks"]
    )
    status = {"ranked": "Leading candidate", "tied": "Tied candidates", "abstained": "Abstained"}[
        report["outcome"]
    ]
    signals = ""
    if report["references"]:
        cards = "".join(_signal(lookup[ref], report) for ref in report["references"])
        signals = f"""<h2>Leading signals</h2><div class="cards">{cards}</div>
<p class="note">Slate bars show the period before onset and teal bars the period after.
Each chart uses its own scale. Bars show
{report["trend_bin_seconds"]}-second medians. A cross marks a missing bin.
The score uses the full window on each side.</p>"""
    nav = f"""<a href="index.html">All incidents</a>
<a href="{previous}.html">Previous</a><a href="{following}.html">Next</a>
<a href="{identifier}.json">JSON</a>"""
    body = f"""<article class="lead" id="summary">
<div class="flex"><span class="eyebrow">{status}</span><small>{identifier}</small></div>
<h1>{escape(_title(report))}</h1>
<p>{escape(report["explanation"])} {_refs(report["references"])}</p>
<p class="note">{escape(report["limitations"])}</p></article>
{signals}
<h2>What to check next</h2><article><ol>{checks}</ol></article>
<h2>Service ranking</h2>{_services(report, lookup)}
<p class="note">Only positive scores receive ranks. A tie takes the last occupied position.
A dash in the score column means that the metric evidence was insufficient.</p>
<h2>Metric evidence</h2>
<p>Each row compares medians over {report["window_seconds"]} seconds on either side of onset.
A metric needs {report["minimum_samples_per_window"]} samples per window. The signed change
is the after median minus the before median.</p>
<p class="note">Above threshold, score = 1 − threshold / absolute change. Otherwise the
score is zero. For a constant reference, the scorer uses the relative floor alone.
B / A gives the before and after sample counts.</p>
{_evidence(report)}
<footer><a href="#summary">Back to diagnosis</a> ·
<a href="{identifier}.json">Full precision evidence and provenance</a></footer>"""
    return _page(_title(report), nav, body)


def _index(reports):
    rows = []
    for report in reports:
        identifier = report["incident_id"]
        refs = report["references"]
        metrics = {r["id"]: r["metric"] for r in report["evidence"]}
        signal = escape(metrics[refs[0]]) if refs else "—"
        rows.append(f"""<tr><td><a href="{identifier}.html">Open {identifier[4:12]}</a></td>
<td><strong>{escape(_title(report))}</strong></td><td>{signal}</td>
<td>{_number(report["services"][0]["score"])}</td>
<td>{_number(report["score_gap"])}</td></tr>""")
    table = _table(["Incident", "Leading service", "Metric", "Score", "Gap"], rows)
    body = f"""<div class="eyebrow">RE2 · Online Boutique · Metrics only</div>
<h1>Incident diagnoses</h1>
<p>Explore {len(reports)} recordings around known onsets. Open an incident to compare
service rankings, inspect metric changes and plan the next checks.</p>
<h2>Closest rankings first</h2>
<p class="note">Gap is the difference between the two highest positive scores.
A dash means fewer than two services qualified. Scores measure relative changes.</p>
{table}<footer>Retrospective analysis · No injected labels appear in the diagnoses.</footer>"""
    return _page("Incident diagnoses", '<a href="index.json">JSON index</a>', body)


def write_reports(output, reports):
    ordered = sorted(
        reports, key=lambda r: (r["score_gap"] is None, r["score_gap"], r["incident_id"])
    )
    ids = [r["incident_id"] for r in ordered]
    if (
        not ids
        or len(set(ids)) != len(ids)
        or any(not re.fullmatch(r"inc_[a-f0-9]{32}", name) for name in ids)
    ):
        raise ValueError("Expected distinct opaque report IDs.")
    output.mkdir(parents=True, exist_ok=True)
    index = []
    for i, report in enumerate(ordered):
        page = _incident(report, ids[i - 1], ids[(i + 1) % len(ids)])
        (output / f"{ids[i]}.html").write_text(page, encoding="utf-8")
        (output / f"{ids[i]}.json").write_bytes(canonical_json(report).encode())
        index.append(
            {key: report[key] for key in ("incident_id", "leaders", "outcome", "score_gap")}
        )
    (output / "index.json").write_bytes(canonical_json({"incidents": index}).encode())
    (output / "index.html").write_text(_index(ordered), encoding="utf-8")
