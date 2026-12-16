"""Score the frozen RE2 validation cohort, then apply its predeclared decision rule."""

from pathlib import Path

import pandas as pd
from freeze_re2_validation import evaluate_validation, validation_plan
from prepare_re2_validation_set import (
    PREDICTIONS_PATH,
    REGISTRY_PATH,
    SELECTION_PATH,
    prepare,
    require_record,
)
from prepare_training_set import digest, read_json
from run_re2_fusion import summarize
from run_re2_temporal_graph import METHODS, predict
from run_re2_training_audit import read_telemetry

from rootiq.detection.statistical import json_safe_records
from rootiq.evaluation.re2_validation import BASELINE, CHALLENGER
from rootiq.evaluation.splits import canonical_json
from rootiq.ranking.temporal import TemporalConfig

ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = Path("reports/generated/re2_validation")


def blind_scores(root, schedule, hashes):
    """Pass only opaque IDs, known onsets and blind file hashes into the scoring loop."""
    config = TemporalConfig()
    parts = {}
    for identifier, injection in schedule:
        telemetry = read_telemetry(root, identifier, hashes, include_links=True)
        onset = pd.Timestamp(injection, unit="s", tz="UTC")
        for key, frame in predict(*telemetry, onset, config).items():
            frame.insert(0, "incident_id", identifier)
            parts.setdefault(key, []).append(frame)
    tables = {name: pd.concat(frames, ignore_index=True) for name, frames in parts.items()}
    keys = ["incident_id", "service"]
    expected = tables["service_evidence"].set_index(keys).index.sort_values()
    rankings = tables["rankings"]
    counts = rankings.groupby(keys).size()
    if (
        not counts.index.equals(expected)
        or not counts.eq(len(METHODS)).all()
        or rankings.duplicated([*keys, "method"]).any()
        or set(rankings.method) != set(METHODS)
        or set(rankings.incident_id) != {identifier for identifier, _ in schedule}
    ):
        raise ValueError("Incomplete blind RE2 validation rankings.")
    return tables


def run(root):
    plan, registry = prepare(root, verify_only=True)
    predictions = root / PREDICTIONS_PATH
    selection = root / SELECTION_PATH
    if selection.exists() and not predictions.is_file():
        raise ValueError("Missing blind predictions for the recorded selection.")
    provenance = {
        "schema_version": 1,
        "purpose": "re2_validation_only",
        "protocol_sha256": plan["protocol_sha256"],
        "split_sha256": plan["split_sha256"],
        "plan_sha256": registry["plan_sha256"],
        "registry_sha256": digest(root / REGISTRY_PATH),
    }
    cases = registry["cases"]
    schedule = [(c["incident_id"], c["inject_time"]) for c in cases]
    hashes = {k: v for k, v in registry["file_sha256"].items() if k.startswith("data/blind/")}
    tables = blind_scores(root, schedule, hashes)
    if validation_plan(root) != plan:
        raise ValueError("Validation plan changed during scoring.")
    require_record(root / REGISTRY_PATH, registry, create=False)
    batch = {**provenance, "rankings": json_safe_records(tables["rankings"])}
    require_record(predictions, batch, create=not selection.exists())
    saved = read_json(predictions)
    if saved != batch:
        raise ValueError("Predictions changed while reading the blind batch.")
    # The first label join uses only the persisted, complete batch.
    rankings = pd.DataFrame(saved["rankings"])
    rankings["score"] = rankings.score.astype(float)
    results, decision = evaluate_validation(plan, cases, rankings)
    tables["incident_results"] = results
    tables["comparison"] = summarize(results, ["method"])
    tables["scenario_results"] = summarize(results, ["root_service", "fault", "method"])
    summary = {
        **provenance,
        "predictions_sha256": digest(predictions),
        "incidents": len(cases),
        "scenarios": int(results.scenario_group.nunique()),
        "trace_starts_after_metrics": registry["trace_starts_after_metrics"],
        "decision": decision,
        "comparison": json_safe_records(tables["comparison"]),
        "scenario_results": json_safe_records(tables["scenario_results"]),
    }
    require_record(predictions, batch, create=False)
    require_record(selection, summary, create=True)
    return summary, tables


def report(output, summary, tables):
    output.mkdir(parents=True, exist_ok=True)
    for name, frame in tables.items():
        frame.to_csv(output / f"{name}.csv", index=False)
    (output / "summary.json").write_bytes(canonical_json(summary).encode())

    def table(frame):
        frame = frame.copy()
        frame.columns = [s.replace("_", " ").capitalize().replace("Mrr", "MRR") for s in frame]
        html = frame.to_html(index=False, border=0, float_format="{:.4f}".format)
        return f'<div class="scroll">{html}</div>'

    decision = summary["decision"]
    rules = {
        "more_top_1_hits": "More first-place hits",
        "no_fewer_top_3_hits": "At least as many top-three hits",
        "no_lower_mrr": "Equal or higher mean reciprocal rank",
        "no_more_abstentions": "No additional abstentions",
    }
    checks = "".join(
        f"<li>{rules[key]} &mdash; <b>{'pass' if passed else 'fail'}</b></li>"
        for key, passed in decision["checks"].items()
    )
    comparison = tables["comparison"].set_index("method")
    eligible = comparison.loc[[BASELINE, CHALLENGER]].reset_index()
    extra = comparison.drop([BASELINE, CHALLENGER]).reset_index()
    scenarios = tables["scenario_results"]
    paired = scenarios.loc[scenarios.method.isin([BASELINE, CHALLENGER])]
    links = " &middot; ".join(
        f'<a href="{key}.csv">{key.replace("_", " ").capitalize()}</a>' for key in tables
    )
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RootIQ · RE2 validation</title>
<style>
body{{font:16px/1.55 system-ui;color:#193748;max-width:1100px;margin:auto;padding:24px}}
header,a,summary{{color:#086766}}header,summary{{font-weight:650}}summary{{cursor:pointer}}
h1,h2{{line-height:1.2}}p{{max-width:85ch}}.scroll{{overflow:auto;margin-bottom:24px}}
aside{{padding:12px 18px;border-left:4px solid #086766;background:#edf5f7}}
table{{width:100%;border-collapse:collapse;font-size:.9rem;font-variant-numeric:tabular-nums}}
td,th{{white-space:nowrap;text-align:right;padding:8px;border-bottom:1px solid #dae6ea}}
thead,tr:hover{{background:#edf5f7}}td:first-child,th:first-child{{text-align:left}}
</style></head><body><header>ROOTIQ / RE2 ONLINE BOUTIQUE / VALIDATION ONLY</header>
<h1>Selected method &middot; {decision["selected"]}</h1>
<p>{summary["incidents"]} incidents across {summary["scenarios"]} scenarios.
Each recording contributes three minutes on either side of a known injection.
Repetitions of the same scenario may be related. Test performance remains unknown.</p>
<p>{summary["trace_starts_after_metrics"]:,} spans started after their recording's final
metric second. All were outside both scoring windows and contributed no evidence.</p>
<h2>Two eligible methods</h2>{table(eligible)}
<aside>The graph without logs must pass all four checks against metrics alone.
<ul>{checks}</ul></aside>
<p>Top columns count incidents where the injected service reached that rank or better.
Ties take the last occupied rank. An unranked service earns zero reciprocal rank.
MRR averages reciprocal rank across all incidents. Better and worse count changes
in reciprocal rank relative to metrics alone.</p>
<h2>Results by injected service and fault</h2>{table(paired)}
<details><summary>Six additional methods for comparison only</summary>{table(extra)}</details>
<h2>Inspect the evidence</h2>
<p>Use incident ID and service to match rankings to signal contributions. The incident
results include the injected service and its rank after the label join.</p>
<p>{links} &middot; <a href="summary.json">Selection and input hashes</a></p>
</body></html>"""
    (output / "index.html").write_text(html, encoding="utf-8")


def main():
    summary, tables = run(ROOT)
    report(ROOT / REPORT_PATH, summary, tables)
    print(tables["comparison"].to_string(index=False))
    print("RE2 validation only.", summary["decision"])
    print(ROOT / REPORT_PATH / "index.html")


if __name__ == "__main__":
    main()
