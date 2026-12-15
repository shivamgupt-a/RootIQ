"""Compare severity, earliest confirmation and dependency ranking on training data."""

import html
import json
from pathlib import Path
from uuid import uuid4

import pandas as pd
from prepare_training_set import digest, prepare, read_json, training_plan
from prepare_validation_set import PLAN_PATH as VALIDATION_PLAN
from run_training_comparison import evaluate, match_coverage
from run_validation_selection import SCORING_FILES, point_settings

from rootiq.data import load_metrics
from rootiq.detection import DetectorConfig, StatisticalDetector
from rootiq.detection.statistical import json_safe_records
from rootiq.evaluation.windows import incident_windows
from rootiq.ranking import rank_services
from rootiq.ranking.dependencies import DependencyGraph, rank_with_dependencies

ROOT = Path(__file__).resolve().parents[1]


def verified_selection(root, split_hash):
    """Bind the actual operating point to validation without reading test telemetry."""
    path = root / "data/private/splits/selected_detector_v1.json"
    selection_hash = digest(path)
    selected = read_json(path)
    final_plan = root / "data/private/splits/test_plan_v1.json"
    if final_plan.exists() and read_json(final_plan)["selection_sha256"] != selection_hash:
        raise ValueError("Detector selection changed after the final plan was frozen.")
    validation = read_json(root / VALIDATION_PLAN)
    points = {
        f"statistical/{point['id']}": point for point in validation["selection"]["operating_points"]
    }
    point = points.get(selected["candidate"])
    if (
        selected["method"] != "statistical"
        or selected["split_sha256"] != split_hash
        or validation["split_sha256"] != split_hash
        or selected["validation_plan_sha256"] != digest(root / VALIDATION_PLAN)
        or point is None
        or selected["window_protocol"] != point_settings(validation, point)[0]
        or selected["scoring_sha256"] != {name: digest(root / name) for name in SCORING_FILES}
    ):
        raise ValueError("The detector differs from the validation operating point or inputs.")
    return selected, selection_hash


def score_incident(frame, onset, protocol, graph):
    config = DetectorConfig(**protocol["detector"])
    reference, normal, post = match_coverage(incident_windows(frame, onset, protocol), config)
    detector = StatisticalDetector(config).fit(reference)
    quiet, active = detector.score(normal), detector.score(post)
    graph_ranking, edge_evidence = rank_with_dependencies(active, graph)
    rankings = {
        "severity": rank_services(active),
        "earliest_confirmation": rank_services(active, method="earliest"),
        "dependency_timing": graph_ranking,
    }
    alert_bins = int(quiet.confirmed.any(axis=1).sum())
    predictions = []
    for method, ranking in rankings.items():
        candidates = json_safe_records(ranking.drop(columns="supporting_metrics"))
        for candidate, metrics in zip(candidates, ranking.supporting_metrics, strict=True):
            candidate["supporting_metrics"] = metrics
        predictions.append(
            {
                "method": method,
                "normal_alert_bins": alert_bins,
                "normal_bins": len(quiet.confirmed),
                "ranking": candidates,
            }
        )
    return predictions, edge_evidence


def write_report(output, summary, comparisons, status, topology, graph):
    graph_source = html.escape(graph.source_url, quote=True)
    edge_table = pd.DataFrame(
        {"Caller": e.caller, "Callee": e.callee, "Manifest setting": e.setting, "Line": e.line}
        for e in graph.edges
    )

    def table(frame):
        return frame.to_html(index=False, border=0, float_format="{:.3f}".format)

    page = (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>RootIQ dependency and timing study</title>"
        "<style>body{font:16px/1.55 system-ui;max-width:1040px;margin:auto;padding:24px;"
        "color:#20394b}table{border-collapse:collapse;width:100%}"
        "th,td{padding:.5rem;text-align:right;border-bottom:1px solid #dce5e9}"
        "thead{background:#edf5f7}.scroll{overflow:auto}a{color:#086878}</style>"
        "<h1>Dependency and timing study</h1>"
        "<p>Development results on 75 training incidents across 15 scenarios. "
        "Each ranking uses the same statistical detector and known-onset windows.</p>"
        f'<div class="scroll">{table(summary)}</div>'
        "<h2>Changes in the injected service's rank</h2>"
        "<p>Compared with severity ranking. Cases with zero support for the injected "
        "service receive zero reciprocal rank.</p>"
        f'<div class="scroll">{table(comparisons)}</div>'
        "<h2>Evidence on configured calls</h2>"
        f"<p>A callee must confirm ahead of a caller's latency or error signal within "
        f"{graph.max_lag_seconds:g} seconds. Its strongest supported edge contributes at most "
        f"{graph.support_weight:.0%} of its original severity score. Timing is measured at "
        "confirmation, and support describes compatibility with a propagation hypothesis.</p>"
        f'<div class="scroll">{table(status)}</div>'
        "<h2>Online Boutique reference topology</h2>"
        f"<p>{topology['nodes']} components and {topology['edges']} configured calls. "
        f"{topology['median_edges_observed']:g} edges per incident at the median have both "
        "endpoints present in metrics. "
        f'<a href="{graph_source}">Pinned deployment manifest</a>.</p>'
        f'<div class="scroll">{table(edge_table)}</div>'
        '<p><a href="edge_evidence.csv">Per-incident edge evidence</a> · '
        '<a href="scenario_results.csv">Scenario results</a> · '
        '<a href="incident_results.csv">Incident results</a> · '
        '<a href="predictions.jsonl">Blind rankings</a> · '
        '<a href="summary.json">Summary and provenance</a></p></html>'
    )
    (output / "index.html").write_text(page, encoding="utf-8")


def main():
    split, names = training_plan(ROOT)
    registry = prepare(ROOT, split, names, verify_only=True)
    topology_path = ROOT / "configs/online_boutique_topology.json"
    selected, selection_hash = verified_selection(ROOT, registry["split_sha256"])
    graph = DependencyGraph.from_config(read_json(topology_path))
    inputs = {
        "topology": digest(topology_path),
        "selected_detector": selection_hash,
        "training_registry": digest(ROOT / "data/private/training_set.json"),
        "scenario_split": registry["split_sha256"],
    }
    protocol = selected["window_protocol"]
    cases = {case["incident_id"]: case for case in registry["cases"]}
    predictions, evidence = [], []
    for count, (identifier, case) in enumerate(cases.items(), 1):
        path = f"data/blind/{identifier}/metrics.parquet"
        frame = load_metrics(ROOT / path)
        if digest(ROOT / path) != registry["file_sha256"][path]:
            raise ValueError("Blind training telemetry changed.")
        onset = pd.Timestamp(case["inject_time"], unit="s", tz="UTC")
        rows, edges = score_incident(frame, onset, protocol, graph)
        predictions.extend({"incident_id": identifier, **row} for row in rows)
        evidence.append(edges.assign(incident_id=identifier))
        if count % 15 == 0:
            print(f"Scored {count}/{len(cases)} training incidents.", flush=True)
    output = ROOT / "reports/generated/dependency_study"
    output.mkdir(parents=True, exist_ok=True)
    pending = output / f".{uuid4().hex}.jsonl"
    try:
        pending.write_text(
            "".join(json.dumps(row, allow_nan=False) + "\n" for row in predictions),
            encoding="utf-8",
        )
        pending.replace(output / "predictions.jsonl")
    finally:
        pending.unlink(missing_ok=True)
    rows = pd.DataFrame([evaluate(row, cases[row["incident_id"]]) for row in predictions])
    edges = pd.concat(evidence, ignore_index=True)
    summary = rows.groupby("method", sort=False, as_index=False).agg(
        incidents=("incident_id", "size"),
        root_first=("hit_at_1", "sum"),
        root_top3=("hit_at_3", "sum"),
        mrr=("rr", "mean"),
        abstentions=("abstained", "sum"),
    )
    by_case = rows.pivot(index="incident_id", columns="method", values="rr")
    comparisons = []
    for method in ["earliest_confirmation", "dependency_timing"]:
        delta = by_case[method] - by_case.severity
        comparisons.append(
            {
                "method": method,
                "improved": int(delta.gt(0).sum()),
                "unchanged": int(delta.eq(0).sum()),
                "worsened": int(delta.lt(0).sum()),
            }
        )
    outcomes = pd.DataFrame(comparisons)
    status = edges.groupby("status", as_index=False).size().rename(columns={"size": "edge_checks"})
    topology = {
        "nodes": len(graph.nodes),
        "edges": len(graph.edges),
        "source": graph.source_url,
        "median_edges_observed": float(
            edges.status.ne("endpoint_not_in_telemetry").groupby(edges.incident_id).sum().median()
        ),
        "incidents_with_support": int(edges.loc[edges.support.gt(0), "incident_id"].nunique()),
    }
    scenarios = rows.groupby(["scenario_group", "method"], as_index=False).agg(
        incidents=("incident_id", "size"),
        root_first=("hit_at_1", "sum"),
        root_top3=("hit_at_3", "sum"),
        mrr=("rr", "mean"),
    )
    rows.to_csv(output / "incident_results.csv", index=False)
    scenarios.to_csv(output / "scenario_results.csv", index=False)
    edges.to_csv(output / "edge_evidence.csv", index=False)
    report = {
        "scope": "training only, known onset",
        "inputs_sha256": inputs,
        "topology": topology,
        "detector": selected["candidate"],
        "max_lag_seconds": graph.max_lag_seconds,
        "support_weight": graph.support_weight,
        "results": summary.to_dict("records"),
        "rank_changes": comparisons,
        "edge_checks": status.to_dict("records"),
    }
    (output / "summary.json").write_text(
        json.dumps(report, indent=2, allow_nan=False), encoding="utf-8"
    )
    write_report(output, summary, outcomes, status, topology, graph)
    print(summary.to_string(index=False))
    print(outcomes.to_string(index=False))
    print(output / "index.html")


if __name__ == "__main__":
    main()
