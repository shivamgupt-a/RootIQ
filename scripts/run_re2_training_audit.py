"""Audit matched windows of the registered RE2 training incidents offline."""

import json
from pathlib import Path

import pandas as pd
from prepare_re2_training_set import REGISTRY_PATH, prepare
from prepare_training_set import digest

from rootiq.data import load_metrics
from rootiq.evaluation.re2_training import TRAINING_MINUTES, training_windows

ROOT = Path(__file__).resolve().parents[1]


def read_telemetry(root, incident_id, hashes, *, include_links=False):
    """Read and verify the blind fields shared by the training audit and ranking study."""
    blind = root / "data/blind" / incident_id
    metrics = load_metrics(blind / "metrics.parquet")
    logs = pd.read_parquet(blind / "logs.parquet", columns=["time", "service", "template_id"])
    columns = ["service", "start", "end", "duration_us", "status_code"]
    if include_links:
        columns.extend(["trace_id", "span_id", "parent_span_id"])
    spans = pd.read_parquet(blind / "traces.parquet", columns=columns)
    for name in ("metrics", "logs", "traces"):
        file = blind / f"{name}.parquet"
        if digest(file) != hashes[file.relative_to(root).as_posix()]:
            raise ValueError("RE2 blind data changed while reading telemetry.")
    return metrics, logs, spans


def read_windows(root, case, hashes):
    onset = pd.Timestamp(case["inject_time"], unit="s", tz="UTC")
    return training_windows(*read_telemetry(root, case["incident_id"], hashes), onset)


def collect(root, registry):
    parts = {}
    for position, case in enumerate(registry["cases"], 1):
        tables = read_windows(root, case, registry["file_sha256"])
        for name, frame in tables.items():
            frame.insert(0, "incident_id", case["incident_id"])
            parts.setdefault(name, []).append(frame)
        if position % 10 == 0:
            print(f"Summarized {position} training incidents.", flush=True)
    tables = {name: pd.concat(frames, ignore_index=True) for name, frames in parts.items()}
    windows = tables["windows"]
    if (
        len(windows) != 2 * len(registry["cases"])
        or windows.duplicated(["incident_id", "period"]).any()
        or set(windows.period) != {"before", "after"}
    ):
        raise ValueError("Expected a matched pair of windows for each training incident.")
    tables["service_coverage"] = (
        tables["service_activity"]
        .groupby("service", as_index=False)
        .agg(
            metric_windows=("has_metrics", "sum"),
            log_windows=("has_logs", "sum"),
            span_windows=("has_spans", "sum"),
            all_three_windows=("has_all_three", "sum"),
        )
    )
    summary = {
        "scope": "RE2-OB training only, known injection time",
        "dataset_revision": registry["dataset_revision"],
        "split_sha256": registry["split_sha256"],
        "incidents": len(registry["cases"]),
        "scenarios": len({c["scenario_group"] for c in registry["cases"]}),
        "file_count": len(registry["file_sha256"]),
        "recording_rows": pd.DataFrame([c["counts"] for c in registry["cases"]]).sum().to_dict(),
        "minutes_each_side": TRAINING_MINUTES,
        "windows": len(windows),
        "windows_with_all_modalities": int(
            windows[["metric_seconds", "log_seconds", "span_start_seconds"]].gt(0).all(axis=1).sum()
        ),
        "active_seconds": {
            col: {
                "minimum": int(windows[col].min()),
                "median": float(windows[col].median()),
                "all_seconds_observed": int(windows[col].eq(60 * TRAINING_MINUTES).sum()),
            }
            for col in ("metric_seconds", "log_seconds", "span_start_seconds")
        },
        "window_totals": windows[["metric_rows", "messages", "spans", "status_missing"]]
        .sum()
        .to_dict(),
    }
    return summary, tables


def report(output, summary, tables):
    output.mkdir(parents=True, exist_ok=True)
    for name, frame in tables.items():
        frame.to_csv(output / f"{name}.csv", index=False)
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8"
    )
    rows = summary["recording_rows"]
    seconds = pd.DataFrame.from_dict(summary["active_seconds"], orient="index")
    seconds = seconds.rename_axis("signal").reset_index()
    seconds["signal"] = seconds.signal.map(
        {
            "metric_seconds": "Metric readings",
            "log_seconds": "Log messages",
            "span_start_seconds": "Completed span starts",
        }
    )

    def table(frame):
        display = frame.rename(columns=lambda col: col.replace("_", " ").capitalize())
        return display.to_html(index=False, border=0, float_format="{:g}".format)

    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RootIQ · RE2 training coverage</title>
<style>
body{{font:16px/1.55 system-ui;color:#20394b;max-width:960px;margin:auto;padding:24px}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}
td,th{{padding:9px;border-bottom:1px solid #dbe6ec;text-align:right}}
td:first-child,th:first-child{{text-align:left}}thead{{background:#edf5f7}}
.scroll{{overflow:auto}}a{{color:#086878}}
</style></head><body>
<h1>RE2 training coverage</h1>
<p>Verified {summary["incidents"]} training incidents across {summary["scenarios"]} scenarios.
The recordings contain {rows["metrics"]:,} metric timestamps, {rows["logs"]:,} log messages
and {rows["traces"]:,} trace spans. This report measures available evidence before scoring.</p>
<h2>Activity around injection</h2>
<p>Each recording contributes {summary["minutes_each_side"]} minutes before injection and
the same duration starting at injection. Only spans that finish within their period are
included. {summary["windows_with_all_modalities"]} of {summary["windows"]} windows have
at least one observation of each kind somewhere in the application.</p>
<div class="scroll">{table(seconds)}</div>
<p>Minimum and median count distinct active seconds per window. The last column counts
windows with activity in every second. A quiet second can also reflect sparse traffic.</p>
<h2>Windows with evidence by recorded service name</h2>
<p>Each column counts windows out of {summary["windows"]}. The last column requires all
three sources in the same window for the same name. <code>frontend</code> and
<code>frontendservice</code> remain separate. Error rates exclude missing status codes.</p>
<div class="scroll">{table(tables["service_coverage"])}</div>
<p>Join the service and metric tables on incident ID, period and service. Blank values
indicate missing evidence. Metric percentiles use the recorded units.</p>
<p><a href="windows.csv">Windows</a> · <a href="service_coverage.csv">Coverage</a> ·
<a href="service_activity.csv">Service activity</a> ·
<a href="metric_activity.csv">Metric statistics</a> ·
<a href="summary.json">Summary and provenance</a></p></body></html>"""
    (output / "index.html").write_text(page, encoding="utf-8")


def main():
    registry = prepare(ROOT, verify_only=True)
    registry_hash = digest(ROOT / REGISTRY_PATH)
    summary, tables = collect(ROOT, registry)
    if digest(ROOT / REGISTRY_PATH) != registry_hash:
        raise ValueError("RE2 training registry changed during the audit.")
    summary["registry_sha256"] = registry_hash
    output = ROOT / "reports/generated/re2_training"
    report(output, summary, tables)
    print(tables["service_coverage"].to_string(index=False))
    print(output / "index.html")


if __name__ == "__main__":
    main()
