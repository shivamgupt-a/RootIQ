"""Offline presentation of the published ranking comparison."""

from html import escape

import pandas as pd

from rootiq.diagnosis_report import STYLE
from rootiq.evaluation.published import METHODS
from rootiq.evaluation.splits import canonical_json


def table(rows, fields):
    html = (
        pd.DataFrame(rows)[list(fields)]
        .rename(columns=fields)
        .to_html(index=False, border=0, na_rep="—", float_format=lambda v: f"{v:.3f}")
    )
    return f'<div class="scroll">{html}</div>'


def render(report):
    sections = []
    fields = {
        "method": "Scorer",
        "top_1": "Top 1",
        "top_3": "Top 3",
        "top_5": "Top 5",
        "mrr": "MRR",
        "no_diagnosis": "No diagnosis",
        "abstained": "Abstained",
        "tied": "Top ties",
        "rootiq_only": "RootIQ only",
        "method_only": "Scorer only",
    }
    for dataset, name, scope in (
        ("RE3-SS", "Sock Shop", "New application"),
        ("RE3-OB", "Online Boutique", "Previously inspected"),
    ):
        if not any(row["dataset"] == dataset for row in report["overall"]):
            continue
        sections.append(f'<h2>{name}</h2><p class="eyebrow">{dataset} · {scope}</p>')
        for mode in ("Automatic", "Known"):
            rows = [r for r in report["overall"] if r["dataset"] == dataset and r["mode"] == mode]
            rows.sort(key=lambda r: METHODS.index(r["method"]))
            if not rows:
                continue
            n = rows[0]["n"]
            bars = []
            for row in rows:
                label = escape(row["method"])
                hits = row["top_1"]
                color = "#0c8173" if row["method"] == "RootIQ" else "#5773a4"
                bars.append(
                    f'<div class="line"><b>{label}</b><div class="track">'
                    f'<i style="width:{100 * hits / n:.3f}%;background:{color}"></i></div>'
                    f"<strong>{hits}/{n}</strong></div>"
                )
            title = "Shared automatic alerts" if mode == "Automatic" else "Known injection time"
            sections.append(
                f'<article><h3>{title}</h3><div class="bars">{"".join(bars)}</div>'
                f"{table(rows, fields)}</article>"
            )
        scenarios = [r for r in report["scenarios"] if r["dataset"] == dataset]
        scenario_fields = {
            "mode": "Onset",
            "service": "Service",
            "fault": "Fault",
            "n": "Cases",
            **fields,
        }
        sections.append(
            "<details><summary>Inspect results by scenario</summary>"
            + table(scenarios, scenario_fields)
            + "</details>"
        )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RootIQ · Published ranking comparison</title><style>{STYLE}
article{{margin-top:14px}}.bars{{max-width:710px;margin:20px 0}}
.line{{display:grid;grid-template-columns:150px 1fr 52px;gap:10px;
align-items:center;font-size:14px;margin:7px 0}}
.track{{background:#e6edf3;border-radius:6px}}i{{display:block;height:12px;border-radius:6px}}
summary{{cursor:pointer;color:#006a5f;font-weight:650}}details{{margin-top:14px}}
code{{overflow-wrap:anywhere}}td:first-child{{font-weight:600}}
</style><header><nav><strong>Root<span>IQ</span></strong>Phase 24 · RE3</nav></header>
<main><div class="eyebrow">Paired benchmark · Service localization</div>
<h1>Which scorer ranks the injected service first?</h1>
<p>Bars show first-place hits across all recordings. All scorers use three minutes
on each side of the same onset. Automatic runs share RootIQ’s detector and first
qualifying alert. Known-onset runs isolate ranking from the detection step.</p>
<p>Compare the first three rows for identical inputs. Filtered variants also remove
metrics constant in either window and convert memory to MB. These are adaptations of
the RCAEval 1.0.0 scorers. BARO’s own change-point detector is outside this comparison.</p>
<p class="note">MRR averages reciprocal ranks, with zero credit for missing ranks.
Top ties receive the last tied position. The last two columns count recordings
where only one of the paired methods achieved first place.</p>
{"".join(sections)}
<footer>Repeated fault scenarios are related. Counts are descriptive.
View the individual paired results in incidents.csv.
<br>Prediction batch SHA-256 <code>{escape(report["known_sha256"])}</code></footer>
</main></html>"""


def publish(folder, report, *, verify_only):
    files = {"index.html": render(report), "summary.json": canonical_json(report)}
    for key in ("overall", "scenarios", "incidents"):
        files[key + ".csv"] = pd.DataFrame(report[key]).to_csv(index=False, lineterminator="\n")
    if not verify_only:
        folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        path = folder / name
        if not verify_only and not path.exists():
            with path.open("xb") as stream:
                stream.write(text.encode())
        if path.read_bytes() != text.encode():
            raise ValueError(f"{name} differs from verified benchmark results.")
