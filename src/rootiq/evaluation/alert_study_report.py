"""Self-contained review of paired development replays."""

from html import escape

from rootiq.diagnosis_report import STYLE


def _cell(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.2f}"
    return escape(str(value))


def _table(headers, rows):
    headings = "".join(f'<th scope="col">{escape(h)}</th>' for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in rows)
    return (
        f'<div class="scroll"><table><thead><tr>{headings}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>"
    )


def render(summary, rows, cohorts):
    policies = summary["comparison"]
    current = policies[0]
    grouped = next(p for p in policies if p["policy"] == "Group 10m")
    n = current["incidents"]
    peak = max((p["early_per_hour"] or 0 for p in policies), default=0) or 1
    comparison = []
    details = []
    original = {r["recording"]: r for r in rows if r["policy"] == current["policy"]}
    paired_fields = ("alert_delay_s", "diagnosis_delay_s", "root_rank", "matched_outcome")
    changed = sum(
        any(r[k] != original[r["recording"]][k] for k in paired_fields)
        for r in rows
        if r["policy"] == grouped["policy"]
    )
    for policy in policies:
        name = policy["policy"]
        rate = policy["early_per_hour"]
        width = (rate or 0) * 100 / peak
        bar = f'<div class="rate"><span style="width:{width:.2f}%"></span></div>'
        comparison.append(
            [
                _cell(name),
                bar + _cell(rate),
                *[
                    _cell(policy[k])
                    for k in (
                        "early_alerts",
                        "alerts",
                        "grouped",
                        "missed",
                        "median_alert_s",
                        "max_alert_s",
                        "median_diagnosis_s",
                    )
                ],
                f"{policy['root_first']}/{n}",
                _cell(policy["abstained"]),
                _cell(policy["pending"]),
            ]
        )
        paired = []
        for case in rows:
            if case["policy"] != name:
                continue
            prev = original[case["recording"]]
            early = f"{prev['early_alerts']} → {case['early_alerts']}"
            delay = _cell(prev["alert_delay_s"]) + " → " + _cell(case["alert_delay_s"])
            paired.append(
                [
                    f"{case['recording']:02d}",
                    _cell(case["dataset"]),
                    early,
                    delay,
                    _cell(case["diagnosis_delay_s"]),
                    _cell(case["matched_outcome"]),
                    "—"
                    if not case["matched_alert"]
                    else ("Yes" if case["root_triggered"] else "No"),
                    _cell(case["root_rank"]),
                ]
            )
        groups = " · ".join(
            f"{_cell(c['dataset'])} &nbsp; {_cell(c['early_per_hour'])} early/h, "
            f"{c['matched']}/{c['incidents']} matched"
            for c in cohorts
            if c["policy"] == name
        )
        table = _table(
            [
                "Run",
                "Dataset",
                "Early",
                "Alert (s)",
                "Diagnosis (s)",
                "Outcome",
                "Root triggered",
                "Root rank",
            ],
            paired,
        )
        details.append(f"<details><summary>{_cell(name)}</summary><p>{groups}</p>{table}</details>")
    results = _table(
        [
            "Policy",
            "Early / h",
            "Early",
            "Sent",
            "Grouped",
            "Missed",
            "Alert (s)",
            "Max (s)",
            "Diagnosis (s)",
            "Top 1",
            "Abstain",
            "Pending",
        ],
        comparison,
    )
    metrics = _table(
        ["Metric", "Direction", "Early alerts"],
        [
            [_cell(s["metric"]), _cell(s["direction"]), _cell(s["alerts"])]
            for s in summary["current_early_signals"]
        ],
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RootIQ · Alert reliability</title><style>{STYLE}
.rate{{display:inline-block;width:92px;background:#eaf1f6;margin-right:12px;border-radius:8px}}
.rate span{{display:block;height:9px;border-radius:8px;background:#138477}}
td:nth-child(2){{font-variant-numeric:tabular-nums}}.stats strong{{font-size:27px}}
details{{background:white;border:1px solid #d9e3eb;border-radius:10px;padding:14px;margin:8px 0}}
summary{{font-weight:650;cursor:pointer;color:#005d54}}
</style><header><nav><strong>Root<span>IQ</span></strong>Development study</nav></header>
<main><div class="eyebrow">Online Boutique · {n} recordings · {len(policies)} policies</div>
<h1>Alert volume and detection reliability</h1>
<p>Compare the same recordings under different notification rules. Injection times
enter only after all event histories have been computed.</p>
<article class="lead"><div class="eyebrow">Current policy</div><div class="stats">
<div><strong>{current["early_alerts"]}</strong>Early alerts</div>
<div><strong>{current["eligible_s"]:,} s</strong>Eligible exposure</div>
<div><strong>{_cell(current["early_per_hour"])}</strong>Early alerts / hour</div>
<div><strong>{current["matched"]}/{n}</strong>Matched</div>
<div><strong>{current["root_first"]}/{n}</strong>Ranked first</div></div>
<p><strong>Grouping alone</strong> withheld {grouped["grouped"]} repeat notifications,
including {current["early_alerts"] - grouped["early_alerts"]} before injection.
The matched alert time, diagnosis time, outcome or injected service rank changed
in {changed} of {n} recordings.</p></article>
<h2>Policy comparison</h2>
<p>Shorter bars indicate fewer early notifications per eligible hour. Check misses and
worst delay before choosing a quieter rule. Times are medians except Max, the slowest
matched alert. Top 1 includes all recordings. Abstentions and pending cases cover all
sent notifications.</p>{results}
<article><strong>Why the quietest rule needs a stress test</strong>
<p>At multiplier 24, the 5% reference floor requires a change greater than 120%
of the baseline. A nonnegative metric falling to zero cannot trigger it.
Rises 24 keeps the original threshold for downward changes. Grouping suppresses
repeat notifications for the same metric and direction within ten minutes.
It can hide a second incident.</p></article>
<h2>Which recordings changed?</h2>
<p>Open any row to compare current → candidate. A match requires fully post-injection
support and confirmation within {summary["match_seconds"]} seconds. Root triggered
means the injected service supplied at least one signal in that first match.</p>
{"".join(details)}
<h2>Early triggers under the current policy</h2>
<p>A single alert can contain several metrics. Counts overlap.
See early_triggers.csv for the original reference, threshold and smallest bin shift.</p>
{metrics}<footer>Development data only. Unrelated events are not exhaustively labelled.
These rates cannot establish a production false-positive rate. No detector setting
was deployed by this study.</footer></main></html>"""
