"""Generate an offline RE2-OB report from the verified development incidents."""

import html
import json
from pathlib import Path

import pandas as pd
from prepare_re2_development_set import MODALITIES, REGISTRY_PATH, development_plan, prepare
from prepare_training_set import digest, read_json

from rootiq.data import load_metrics
from rootiq.evaluation.re2 import PERIOD_MINUTES, TRACE_ALIASES, compare_edges, recording_evidence
from rootiq.ranking.dependencies import DependencyGraph

ROOT = Path(__file__).resolve().parents[1]


def table(frame):
    display = frame.copy()
    for col in display:
        if pd.api.types.is_numeric_dtype(display[col]) and col != "in_reference":
            fmt = "{:,.3f}" if col.startswith("p95_duration") else "{:,.0f}"
            display[col] = display[col].map(lambda n: "—" if pd.isna(n) else fmt.format(n))
    display.columns = [name.replace("_", " ").capitalize() for name in display]
    content = display.to_html(index=False, border=0, na_rep="—")
    return f'<div class="scroll">{content}</div>'


def render(tables, summary):
    recordings = tables["recordings"]
    comparison = tables["edge_comparison"]
    matches = summary["reference_matches"]
    overview = recordings.drop(columns=["incident_id", "metric_rows", "metric_columns"])
    edges = comparison.loc[comparison.comparison.eq("frontend_alias")].drop(columns="comparison")
    details = []
    for number, group in tables["service_activity"].groupby("recording"):
        before = group.loc[group.period.eq("before")].set_index("service")
        after = group.loc[group.period.eq("after")].set_index("service")
        cols = ["metric_columns_observed", "messages", "templates", "spans", "p95_duration_ms"]
        paired = pd.DataFrame(
            {
                f"{name}_{period}": values[name]
                for name in cols
                for period, values in [("before", before), ("after", after)]
            }
        )
        details.append(
            f"<details open><summary>Recording {number}</summary>{table(paired.reset_index())}"
            "</details>"
        )
    links = " · ".join(
        f'<a href="{name}.csv">{name.replace("_", " ").capitalize()}</a>' for name in tables
    )
    source = html.escape(summary["reference_url"], quote=True)
    total = summary["totals"]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RootIQ · RE2 evidence</title>
<style>
body{{font:16px/1.55 system-ui;color:#20394b;max-width:1120px;margin:auto;padding:24px}}
table{{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}}
th,td{{padding:8px;text-align:right;border-bottom:1px solid #dbe6ec}}
th:first-child,td:first-child{{text-align:left;position:sticky;left:0;background:white}}
thead th,thead th:first-child{{background:#edf5f7;text-align:right}}
summary{{cursor:pointer;font-weight:600}} details,h2{{margin-top:24px}}
.scroll{{overflow:auto;margin:12px 0}} a{{color:#086878}}
</style></head><body>
<h1>RE2 Online Boutique evidence</h1>
<p>{len(recordings)} development incidents with {total["messages"]:,} log messages and
{total["spans"]:,} spans. The harness supplies the injection time for comparison.
These recordings describe telemetry coverage. No detector was evaluated here.</p>
<h2>Recording quality</h2>
<p>{total["status_missing"]:,} spans have unknown status. Only observed codes contribute
to error rates. A missing parent ID is separate from a reference to an absent span.</p>
{table(overview)}
<h2>Which configured calls appeared?</h2>
<p>Exact trace names match {matches["exact"]} of {summary["reference_edges"]} configured calls.
Treating <code>frontendservice</code> as <code>frontend</code> gives
{matches["frontend_alias"]} matches, shown below. This alias is an assumption.
The <a href="{source}">reference manifest</a> may differ from the recorded deployment.</p>
<p>Counts cover the entire recording. Each child span has a parent in the same trace
and a different service. A missing edge can reflect incomplete instrumentation.</p>
{table(edges)}
<h2>Service activity around injection</h2>
<p>Each period covers {PERIOD_MINUTES} minutes. The after period starts at injection.
Spans must start and finish within a period. Durations are in milliseconds.
A dash means no recorded evidence for the service and modality in that period.
Names are shown exactly as recorded. Message templates group similar text without
assigning severity.</p>
{"".join(details)}
<h2>Download the evidence</h2>
<p>{links} · <a href="summary.json">Summary and provenance</a></p>
</body></html>"""


def main():
    plan = development_plan(ROOT)
    registry = prepare(ROOT, plan, verify_only=True)
    topology = ROOT / "configs/online_boutique_topology.json"
    graph = DependencyGraph.from_config(read_json(topology))
    collected = {}
    for number, case in enumerate(registry["cases"], 1):
        identifier = case["incident_id"]
        blind = ROOT / "data/blind" / identifier
        evidence = recording_evidence(
            load_metrics(blind / "metrics.parquet"),
            pd.read_parquet(blind / "logs.parquet"),
            pd.read_parquet(blind / "traces.parquet"),
            pd.Timestamp(case["inject_time"], unit="s", tz="UTC"),
        )
        for modality in MODALITIES:
            path = blind / f"{modality}.parquet"
            if digest(path) != registry["file_sha256"][path.relative_to(ROOT).as_posix()]:
                raise ValueError("Blind RE2 data changed during analysis.")
        for name, data in evidence.items():
            data.insert(0, "incident_id", identifier)
            data.insert(0, "recording", number)
            collected.setdefault(name, []).append(data)
    tables = {name: pd.concat(parts, ignore_index=True) for name, parts in collected.items()}
    comparison = compare_edges(tables["trace_edges"], graph)
    tables["edge_comparison"] = comparison
    matched = comparison.in_reference & comparison.incidents_observed.gt(0)
    totals = (
        tables["recordings"]
        .drop(columns=["recording", "incident_id", "metric_columns", "direct_edges"])
        .sum()
        .to_dict()
    )
    summary = {
        "scope": "RE2-OB development only, known onset",
        "incidents": len(registry["cases"]),
        "dataset_revision": plan["dataset_revision"],
        "registry_sha256": digest(ROOT / REGISTRY_PATH),
        "reference_sha256": digest(topology),
        "reference_url": graph.source_url,
        "reference_edges": len(graph.edges),
        "reference_matches": matched.groupby(comparison.comparison).sum().to_dict(),
        "comparison_only_aliases": TRACE_ALIASES,
        "minutes_per_period": PERIOD_MINUTES,
        "totals": totals,
    }
    output = ROOT / "reports/generated/re2_evidence"
    output.mkdir(parents=True, exist_ok=True)
    for name, data in tables.items():
        data.to_csv(output / f"{name}.csv", index=False)
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8"
    )
    (output / "index.html").write_text(render(tables, summary), encoding="utf-8")
    print(tables["recordings"].drop(columns="incident_id").to_string(index=False))
    print("Reference matches", summary["reference_matches"])
    print(output / "index.html")


if __name__ == "__main__":
    main()
