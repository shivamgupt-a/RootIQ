"""Ground RE2 service hypotheses in the frozen scorer's blind metric evidence."""

import re

import pandas as pd

from rootiq.data.validation import validate_observations
from rootiq.detection.statistical import json_safe_records
from rootiq.evaluation.re2_test import FIELDS, predict_metrics
from rootiq.evaluation.re2_training import TRAINING_MINUTES
from rootiq.ranking.temporal import TemporalConfig

WINDOW = 60 * TRAINING_MINUTES
BIN = 10
MIN_SAMPLES = TemporalConfig().fusion.min_metric_samples
EVIDENCE_FIELDS = (
    "service",
    "metric",
    "before_samples",
    "after_samples",
    "before_median",
    "after_median",
    "scale_policy",
    "reference_scale",
    "threshold",
    "metric_score",
)

# These are investigation prompts, never inferred failure labels or repair actions.
CHECKS = {
    "latency": "Compare local processing time with downstream wait time in request traces.",
    "cpu": "Compare CPU usage with request volume, throttling and recent deployment changes.",
    "mem": "Check working-set growth, allocation rates and garbage collection against traffic.",
    "socket": "Compare open connections with pool limits, connection churn and timeout counts.",
    "diskio": "Compare read and write volume with storage queue depth and I/O wait.",
    "workload": "Check traffic per route and whether retries or a routing change altered demand.",
    "load": "Compare request rates, queued work and worker availability.",
    "error": "Group failures by status and route, then inspect a sample of affected requests.",
}


def _trends(metrics, onset, names):
    """Bin every displayed series together, keeping exact half-open interval boundaries."""
    if not names:
        return {}
    width = pd.Timedelta(seconds=WINDOW)
    window = metrics.loc[(metrics.index >= onset - width) & (metrics.index < onset + width), names]
    bins = (window.index - (onset - width)) // pd.Timedelta(seconds=BIN)
    values = window.groupby(bins).median().reindex(range(2 * WINDOW // BIN))
    return {
        name: [None if pd.isna(value) else float(value) for value in series]
        for name, series in values.items()
    }


def _evidence(details):
    records = json_safe_records(details.sort_values(["service", "metric"]))
    for number, row in enumerate(records, 1):
        row["id"] = f"E{number:03d}"
        before, after = row["before_median"], row["after_median"]
        row["change"] = None if before is None or after is None else after - before
        if row["metric_score"] is None:
            row["status"] = "insufficient_samples"
        elif row["metric_score"] > 0:
            row["status"] = "above_threshold"
        else:
            row["status"] = "within_threshold"
    return records


def _actions(leaders, second, evidence):
    if not leaders:
        return [
            {
                "references": [],
                "check": "Verify metric coverage and onset alignment before assigning a cause.",
            }
        ]
    actions = []
    for leader in leaders:
        ref = leader["evidence_id"]
        metric = evidence[ref]["metric"]
        family = metric.rsplit("_", 1)[-1].split("-")[0]
        check = CHECKS.get(family, "Check metric collection and workload changes near onset.")
        actions.append({"references": [ref], "check": f"Inspect {leader['service']}. {check}"})
    peers = leaders if len(leaders) > 1 else [leaders[0], *second]
    if len(peers) > 1:
        names = " and ".join(row["service"] for row in peers)
        actions.append(
            {
                "references": [row["evidence_id"] for row in peers],
                "check": f"Compare request traces for {names}. Check for a shared dependency or "
                "propagated delay before assigning responsibility.",
            }
        )
    return actions


def diagnose(incident_id, metrics, onset):
    """Explain one opaque incident without receiving source names or evaluation labels."""
    validate_observations(metrics, onset)
    return explain_scores(incident_id, metrics, onset, predict_metrics(metrics, onset))


def explain_scores(incident_id, metrics, onset, tables):
    """Use the three blind tables produced for this recording by predict_metrics."""
    if not isinstance(incident_id, str) or not re.fullmatch(r"inc_[0-9a-f]{32}", incident_id):
        raise ValueError("Expected an opaque incident ID.")
    if set(tables) != {"metric_evidence", "service_evidence", "rankings"}:
        raise ValueError("Expected only blind prediction tables.")
    records = _evidence(tables["metric_evidence"][list(EVIDENCE_FIELDS)])
    evidence = {row["id"]: row for row in records}
    by_metric = {row["metric"]: row for row in records}
    strongest = tables["service_evidence"].set_index("service").strongest_metric
    services = json_safe_records(tables["rankings"][list(FIELDS)])
    trends = _trends(metrics, onset, strongest.dropna().tolist())
    for service in services:
        score = service["score"]
        service["evidence_id"] = None
        if score is None:
            service["status"] = "insufficient_samples"
        elif score == 0:
            service["status"] = "within_threshold"
        else:
            name = strongest.at[service["service"]]
            source = by_metric[name]
            if source["service"] != service["service"] or source["metric_score"] != score:
                raise ValueError("Service score does not match the supporting metric.")
            service["evidence_id"] = source["id"]
            service["status"] = "ranked"
            source["trend"] = trends[name]

    ranked = [s for s in services if s["status"] == "ranked"]
    leaders = [s for s in ranked if s["score"] == ranked[0]["score"]]
    others = ranked[len(leaders) :]
    second = [s for s in others if s["score"] == others[0]["score"]]
    gap = ranked[0]["score"] - ranked[1]["score"] if len(ranked) >= 2 else None
    if not leaders:
        outcome = "abstained"
        explanation = "No service had a qualifying metric shift. There is no leading candidate."
    elif len(leaders) > 1:
        outcome = "tied"
        explanation = (
            f"{len(leaders)} services share the highest score. Each receives rank "
            f"{leaders[0]['rank']} under the last-position tie rule."
        )
    else:
        outcome = "ranked"
        first = leaders[0]
        signal = evidence[first["evidence_id"]]
        direction = "rose" if signal["change"] > 0 else "fell"
        explanation = (
            f"The median of {signal['metric']} {direction} from "
            f"{signal['before_median']:.6g} to {signal['after_median']:.6g}. "
            f"The absolute shift of {abs(signal['change']):.6g} exceeded "
            f"the threshold of {signal['threshold']:.6g}. "
        )
        if second:
            explanation += (
                f"The score for {first['service']} was {first['score']:.6g}, ahead of "
                f"{', '.join(s['service'] for s in second)} by {gap:.6g}. "
                "Its threshold took up a smaller share of the observed change."
            )
        else:
            explanation += "No other service had a qualifying change."

    return {
        "schema_version": 1,
        "incident_id": incident_id,
        "method": "metrics",
        "window_seconds": WINDOW,
        "trend_bin_seconds": BIN,
        "minimum_samples_per_window": MIN_SAMPLES,
        "outcome": outcome,
        "leaders": [s["service"] for s in leaders],
        "score_gap": gap,
        "explanation": explanation,
        "references": [
            s["evidence_id"] for s in (leaders if len(leaders) > 1 else leaders + second)
        ],
        "services": services,
        "evidence": records,
        "next_checks": _actions(leaders, second, evidence),
        "limitations": "The known onset defines both windows. Scores measure relative shifts. "
        "They do not estimate fault probabilities or establish which service caused the incident.",
    }
