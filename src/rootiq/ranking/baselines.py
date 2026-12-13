"""Service suspicion from observed metric evidence, without fault labels."""

import pandas as pd

from rootiq.detection.statistical import DetectionResult


def rank_services(result: DetectionResult, *, method: str = "severity") -> pd.DataFrame:
    """Return all observed component identifiers; scores are not probabilities.

    Severity averages the two strongest metric scores, padding with zero when a
    component has only one measurement. Earliest ranking uses first confirmation
    with severity as a tie-breaker. No graph or causal claim is made.
    """
    if method not in {"severity", "earliest"}:
        raise ValueError("Unknown ranking baseline.")
    rows = []
    supported = result.metric_evidence.loc[result.metric_evidence.family.ne("unknown")]
    for component, metrics in supported.groupby("component", sort=True):
        strongest = metrics.sort_values(["metric_score"], ascending=False, kind="stable").head(2)
        confirmations = metrics.first_confirmation_utc.dropna().sort_values()
        rows.append(
            {
                "service": component,
                "score": float(strongest.metric_score.sum() / 2),
                "score_type": "heuristic_suspicion",
                "metric_count": len(metrics),
                "available_metric_count": int(metrics.observed_bins.gt(0).sum()),
                "coverage": float(metrics.coverage.mean()),
                "confirmed_metric_count": int(metrics.confirmed_bins.gt(0).sum()),
                "status": (
                    "supported"
                    if metrics.confirmed_bins.gt(0).any()
                    else "unavailable"
                    if not metrics.observed_bins.gt(0).any()
                    else "no_confirmed_evidence"
                ),
                "first_confirmation_utc": confirmations.iloc[0] if len(confirmations) else None,
                "supporting_metrics": strongest.index[strongest.metric_score.gt(0)].tolist(),
            }
        )
    table = pd.DataFrame(rows)
    if method == "severity":
        table = table.sort_values(["score", "service"], ascending=[False, True], kind="stable")
    else:
        table = table.sort_values(
            ["first_confirmation_utc", "score", "service"],
            ascending=[True, False, True],
            na_position="last",
            kind="stable",
        )
    table = table.reset_index(drop=True)
    table.insert(0, "rank", range(1, len(table) + 1))
    return table
